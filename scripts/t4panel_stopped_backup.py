#!/usr/bin/env python3
"""Capture one stopped test bot under cooperating runtime and database locks."""
import hmac
import os
from pathlib import Path
import re
import secrets
import shutil
import time
from contextlib import contextmanager, nullcontext

import t4panel_backup_auth as auth
import t4panel_backup_bundle as backup
import t4panel_backup_capacity as capacity
import t4panel_backup_read_lock as database_lock
import t4panel_backup_transaction as transaction
import t4panel_migration_fence as migration_fence
import t4panel_stopped_backup_set as backup_set
from t4panel_coordinated_recovery import check_locks
from t4panel_database_registry_validate import binding as validate_binding
from t4panel_lifecycle import checked_bot
from t4panel_live_recovery import open_fence, verify_fence_root
from t4panel_mutation_fence_seal import verify as verify_seal
from t4panel_recovery_capture import publish
from t4panel_scheduler_control import control_lock
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import lock as intake_lock
from t4panel_update_snapshot import _copy, _sync, _write
from t4panel_update_store import UpdateStore, _root as inbox_directory


def checked_tree(root, bot):
    root = Path(root)
    info = root.lstat()
    if (not root.is_absolute() or os.path.realpath(root) != str(root)
            or info.st_uid != 0 or info.st_mode & 0o022 or not root.is_dir()):
        raise ValueError('unsafe worktree parent')
    tree = root / bot
    if tree.is_symlink() or not tree.is_dir() or os.path.realpath(tree) != str(tree):
        raise ValueError('unsafe bot worktree')
    return tree


def tree_stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid, info.st_ctime_ns)


@contextmanager
def pin_tree(root, bot):
    tree = checked_tree(root, bot)
    parent = os.open(root, DIR)
    try:
        verify_fence_root(root, parent)
        descriptor = os.open(bot, DIR, dir_fd=parent)
        try:
            expected = tree_stamp(os.fstat(descriptor))
            def verify():
                verify_fence_root(root, parent)
                checked_tree(root, bot)
                current = os.stat(bot, dir_fd=parent, follow_symlinks=False)
                if tree_stamp(current) != expected or tree_stamp(os.fstat(descriptor)) != expected:
                    raise ValueError('bot worktree changed during backup')
            verify()
            yield tree, verify
        finally:
            os.close(descriptor)
    finally:
        os.close(parent)


def checked_binding(bot, read_binding):
    value = validate_binding(read_binding())
    if value['botId'] != bot or not re.fullmatch(r'/[A-Za-z0-9_./-]{1,200}', value['socket'], re.ASCII):
        raise ValueError('backup database binding does not match the bot')
    return dict(value)


def credentials(path, socket):
    content = ('[client]\nuser=root\nprotocol=socket\nsocket=' + socket + '\n').encode('ascii')
    _write(path, content)


def check_stopped(manager, bot):
    manager._check_webhook_transition(bot)
    manager._check_fpm_transaction(bot)
    state = manager.state(bot)
    if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
        raise RuntimeError('bot must be stopped and drained before backup')


def checked_destination(destination, operation, bot, tree):
    destination = Path(destination)
    if (not isinstance(operation, str) or not backup_set.OPERATION.fullmatch(operation)
            or not destination.is_absolute() or destination.name != bot + '-' + operation):
        raise ValueError('invalid stopped backup destination')
    parent = private_root(destination.parent, 0)
    if parent == tree or tree in parent.parents or os.path.lexists(destination):
        raise ValueError('unsafe or existing stopped backup destination')
    return parent


def capture_journal_locked(manager, bot, tree, binding, read_binding, key_path, key, stage, operation,
                           guard, fences, inbox_root, state_fd, runtime_locks, dispatch, intake, fence_dir, fence,
                           parent, destination, verify_tree, space, observation):
    snapshot = stage / 'tree'
    snapshot.mkdir(mode=0o700)
    cnf = stage / 'database.cnf'
    credentials(cnf, binding['socket'])
    with database_lock.read_lock(binding['database'], binding['socket']) as db:
        def verify():
            check_locks(manager, bot, state_fd, runtime_locks, intake, dispatch, inbox_root)
            verify_fence_root(fences, fence_dir)
            verify_seal(fence_dir, bot, os.fstat(fence), manager.root_uid)
            guard.verify()
            verify_tree()
            space.verify()
            check_stopped(manager, bot)
            if checked_binding(bot, read_binding) != binding or not hmac.compare_digest(auth.read_key(key_path), key):
                raise RuntimeError('backup binding or key changed')
            if observation is not None:
                guard.verify_binding(binding)
            db.verify()
        verify()
        backup.create(bot, tree, binding['database'], cnf, key_path, snapshot / 'backup',
                      max_sql_bytes=space.sql, max_archive_bytes=space.archive, check_space=space.verify)
        inbox = snapshot / 'inbox'
        inbox.mkdir(mode=0o700)
        store = UpdateStore(bot, inbox_root, owner=manager.root_uid)
        try:
            _copy(store, inbox, max_bytes=space.inbox, check_space=space.verify)
        finally:
            store.close()
        verify()
        if observation is not None:
            _write(snapshot / 'journal.json', observation.snapshot(operation, key))
        _write(snapshot / 'set.json', backup_set.make(snapshot, bot, operation, key, int(time.time()),
            defaults=db.defaults, base_table_count=len(db.tables),
            journal_zone=observation.zone if observation is not None else None))
        backup_set.verify(snapshot, bot, operation, key)
        _sync(snapshot)
        cnf.unlink()
        _sync(stage)
        verify()
        publish(stage, parent, destination)
        verify()
        return backup_set.verify(destination, bot, operation, key)


def capture_locked(manager, bot, tree, binding, read_binding, key_path, key, stage, operation,
                   guard, fences, inbox_root, state_fd, runtime_locks, dispatch, intake, fence_dir, fence,
                   parent, destination, verify_tree, space):
    scope = guard.observe(bot, fence_dir, fence) if hasattr(guard, 'observe') else nullcontext(None)
    with scope as observation:
        return capture_journal_locked(manager, bot, tree, binding, read_binding, key_path, key, stage, operation,
            guard, fences, inbox_root, state_fd, runtime_locks, dispatch, intake, fence_dir, fence,
            parent, destination, verify_tree, space, observation)


def _capture_owned(manager, bot, worktree_root, read_binding, key_path, destination, operation,
                   guard, fences, inbox_root, space):
    checked_bot(bot)
    if (os.geteuid() != 0 or manager.root_uid != 0 or not isinstance(operation, str)
            or not backup_set.OPERATION.fullmatch(operation)):
        raise ValueError('invalid stopped backup request')
    binding, key = checked_binding(bot, read_binding), auth.read_key(key_path)
    destination = Path(destination)
    tree = checked_tree(worktree_root, bot)
    parent = checked_destination(destination, operation, bot, tree)
    inbox_root = inbox_directory(inbox_root, manager.root_uid)
    state_fd = os.open(manager.state_root, DIR)
    stage = parent / ('.stopped-' + bot + '-' + operation + '-' + secrets.token_hex(16))
    try:
        verify_fence_root(manager.state_root, state_fd)
        check_stopped(manager, bot)
        with manager._wait_for_drain(bot, 0) as runtime:
            store = UpdateStore(bot, inbox_root, owner=manager.root_uid)
            try:
                dispatch = dispatch_lock(store)
            finally:
                store.close()
            if dispatch is None:
                raise RuntimeError('update dispatcher is busy')
            try:
                with intake_lock(bot, inbox_root, exclusive=True, owner=manager.root_uid) as intake:
                    fence_dir, fence = open_fence(fences, bot)
                    try:
                        stage.mkdir(mode=0o700)
                        with pin_tree(worktree_root, bot) as (pinned, verify_tree):
                            result = capture_locked(manager, bot, pinned, binding, read_binding, key_path, key,
                                stage, operation, guard, fences, inbox_root, state_fd, runtime,
                                dispatch, intake, fence_dir, fence, parent, destination, verify_tree, space)
                        os.rmdir(stage)
                        return result
                    finally:
                        os.close(fence)
                        os.close(fence_dir)
            finally:
                os.close(dispatch)
    finally:
        os.close(state_fd)
        if stage.is_dir():
            shutil.rmtree(stage)


def capture(manager, bot, worktree_root, read_binding, key_path, destination, operation,
            *, guard, fences, inbox_root):
    """Capture an already stopped bot; external writers and Telegram are not fenced."""
    checked_bot(bot)
    parent = checked_destination(destination, operation, bot, checked_tree(worktree_root, bot))
    with capacity.slot(parent) as space, control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        operation_fd = manager._operation_lock(bot, blocking=False)
        try:
            return _capture_owned(manager, bot, worktree_root, read_binding, key_path, destination,
                                  operation, guard, fences, inbox_root, space)
        finally:
            os.close(operation_fd)


def capture_running(manager, bot, worktree_root, read_binding, key_path, destination, operation,
                    *, guard, fences, inbox_root, recovery_root, timeout=30):
    """Temporarily stop an approved running bot and resume it on ordinary failure."""
    checked_bot(bot)
    if type(timeout) not in (int, float) or not 0 <= timeout <= 300:
        raise ValueError('invalid drain timeout')
    if os.geteuid() != 0 or manager.root_uid != 0:
        raise ValueError('stopped backup requires root-owned lifecycle state')
    tree = checked_tree(worktree_root, bot)
    parent = checked_destination(destination, operation, bot, tree)
    checked_binding(bot, read_binding)
    auth.read_key(key_path)
    inbox_directory(inbox_root, manager.root_uid)
    guard.verify()
    journal = transaction.Journal(recovery_root, bot, operation)
    with capacity.slot(parent) as space, control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        operation_fd = manager._operation_lock(bot, blocking=False)
        try:
            manager._check_webhook_transition(bot)
            manager._check_fpm_transaction(bot)
            migration_fence.assert_unfenced(manager, bot)
            state = manager.state(bot)
            if state['state'] != 'running' or state['draining'] or state['publicRoute'] != 'enabled':
                raise RuntimeError('bot is not running and ready for a cold backup')
            journal.write('preparing', None, create=True)
            stopped = None
            try:
                manager._stop_locked(bot, timeout)
                stopped = transaction.state_stamp(manager, bot)
                journal.write('stopped', stopped)
                result = _capture_owned(manager, bot, worktree_root, read_binding, key_path, destination,
                                        operation, guard, fences, inbox_root, space)
            finally:
                transaction.resume(manager, bot, timeout, journal, stopped)
            if manager.state(bot)['state'] != 'running':
                raise RuntimeError('bot did not resume after backup')
            return result
        finally:
            os.close(operation_fd)
