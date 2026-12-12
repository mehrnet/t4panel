#!/usr/bin/env python3
"""Capture a stopped test bot under cooperating runtime and agent fences."""
import json
import os
from pathlib import Path
import stat
from types import SimpleNamespace
from contextlib import contextmanager

import t4panel_scheduler_cgroup as cgroup
from t4panel_access_epoch import _directory as epoch_directory, _read as read_epoch
from t4panel_backup_transfer_command import read_key
from t4panel_lifecycle import checked_bot
from t4panel_live_recovery import capture_live, verify_fence_root
from t4panel_migration_attestation import _read_fence
from t4panel_scheduler_control import control_lock
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import lock as intake_lock, paused
from t4panel_update_store import _root as inbox_directory
from t4panel_webhook_config import unique_fields
from t4panel_write_transfer_format import identity


def checked_file(path, owner, mode, limit):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != mode or info.st_size > limit):
            raise ValueError('unsafe source fence file')
        content = os.read(descriptor, limit + 1)
        after, current = os.fstat(descriptor), path.lstat()
        stamp = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        if len(content) != info.st_size or stamp(info) != stamp(after) or stamp(info) != stamp(current):
            raise ValueError('source fence changed while reading')
        return content
    finally:
        os.close(descriptor)


def check_prepared(manager, bot, source, target, epoch, operation, gate_root, inbox_root, epoch_root):
    state = manager.state(bot)
    if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
        raise RuntimeError('source runtime is not stopped and fenced')
    _read_fence(manager, bot, epoch, operation)
    intent = manager.state_root / (bot + '.migration-intent')
    observed = json.loads(checked_file(intent, manager.root_uid, 0o600, 4096), object_pairs_hook=unique_fields)
    expected = {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
                'expectedEpoch': epoch - 1, 'operation': operation}
    if (not isinstance(observed, dict) or observed != expected or type(observed.get('schema')) is not int
            or type(observed.get('epoch')) is not int or type(observed.get('expectedEpoch')) is not int):
        raise ValueError('source intent does not match the capture')
    gate_root = Path(gate_root)
    info = gate_root.lstat()
    if (not gate_root.is_absolute() or os.path.realpath(gate_root) != str(gate_root)
            or not stat.S_ISDIR(info.st_mode) or info.st_uid != manager.root_uid or info.st_mode & 0o022):
        raise ValueError('unsafe access gate directory')
    checked_file(gate_root / (bot + '.denied'), manager.root_uid, 0o644, 0)
    epoch_root = epoch_directory(epoch_root, manager.root_uid)
    if read_epoch(epoch_root / (bot + '.epoch'), manager.root_uid) != epoch:
        raise RuntimeError('source epoch changed')
    if not paused(bot, inbox_root, owner=manager.root_uid):
        raise RuntimeError('source intake is not paused')


def check_held(path, descriptor, owner):
    opened, current = os.fstat(descriptor), Path(path).lstat()
    if (not stat.S_ISREG(opened.st_mode) or opened.st_uid != owner or opened.st_nlink != 1
            or opened.st_mode & 0o022 or (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)):
        raise ValueError('held source lock was replaced')


def check_locks(manager, bot, state_fd, runtime_locks, intake_fd, dispatch_fd, inbox_root):
    verify_fence_root(manager.state_root, state_fd)
    runtime, _gid = manager._runtime_directory(bot)
    paths = (manager.scheduler_lock_root / f't4panel-{bot}-php.lock', runtime / 'execution.lock',
             Path(inbox_root) / f'intake-{bot}.lock', Path(inbox_root) / f'dispatch-{bot}.lock')
    for path, descriptor in zip(paths, (*runtime_locks, intake_fd, dispatch_fd), strict=True):
        check_held(path, descriptor, manager.root_uid)
    if cgroup.active(bot):
        raise RuntimeError('scheduler descendants are still running')


def capture_stopped(manager, bot, source, target, epoch, operation, key_path, journal, owner,
                    worktree, database, credentials, destination, *, unit, expected_agent,
                    fences, gate_root, inbox_root, epoch_root, after_capture=lambda _result: None,
                    session_root=None, account_fence=None):
    """Retain local locks; external writers and Telegram remain unverified."""
    checked_bot(bot)
    key = read_key(key_path)
    identity(bot, source, target, epoch, operation, key)
    if os.geteuid() != 0 or manager.root_uid != 0 or epoch < 2:
        raise ValueError('coordinated capture requires a root-owned prepared source')
    if account_fence is not None:
        if (not isinstance(account_fence, dict) or set(account_fence) not in
                ({'socket', 'accounts', 'journalRoot'}, {'socket', 'accounts', 'journalRoot', 'registry'},
                 {'socket', 'accounts', 'journalRoot', 'registry', 'runtimeConfig'})):
            raise ValueError('invalid database account fence configuration')
        if 'runtimeConfig' in account_fence:
            settings = account_fence['runtimeConfig']
            if (not isinstance(settings, dict) or set(settings) not in
                    ({'worktreeParent', 'php'}, {'worktreeParent', 'php', 'tokenizer'})
                    or Path(worktree) != Path(settings['worktreeParent']) / bot):
                raise ValueError('invalid runtime config binding')
        from t4panel_db_account_fence import checked_accounts
        account_fence = {**account_fence, 'accounts': checked_accounts(
            bot, account_fence['accounts'], registered_panel='registry' in account_fence,
            registered_runtime='runtimeConfig' in account_fence)}
    roots = {'T4PANEL_AGENT_ACCESS_GATE_ROOT': gate_root, 'T4PANEL_AGENT_ACCESS_EPOCH_ROOT': epoch_root}
    if session_root is not None:
        roots['T4PANEL_AGENT_REVOCATION_ROOT'] = session_root
    inbox_root = inbox_directory(inbox_root, manager.root_uid)
    state_fd = os.open(manager.state_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        verify_fence_root(manager.state_root, state_fd)
        with control_lock(bot, root=manager.state_root, owner=manager.root_uid):
            lock = manager._operation_lock(bot, blocking=False)
            try:
                with manager._wait_for_drain(bot, 0) as runtime:
                    dispatch = dispatch_lock(SimpleNamespace(root=inbox_root, bot=bot, owner=manager.root_uid))
                    if dispatch is None:
                        raise RuntimeError('update dispatcher is busy')
                    try:
                        with intake_lock(bot, inbox_root, exclusive=True, owner=manager.root_uid) as intake:
                            panel = None
                            if account_fence is not None and 'registry' in account_fence:
                                from t4panel_db_panel_binding import BoundPanel
                                panel = BoundPanel(bot, account_fence['registry'], account_fence['socket'],
                                                   database, account_fence['accounts'])
                            runtime_config = None
                            if account_fence is not None and 'runtimeConfig' in account_fence:
                                from t4panel_db_runtime_binding import BoundRuntime
                                settings = account_fence['runtimeConfig']
                                runtime_config = BoundRuntime(bot, settings['worktreeParent'], settings['php'],
                                    account_fence['socket'], database, account_fence['accounts'], settings.get('tokenizer'))
                            def verify_local():
                                check_locks(manager, bot, state_fd, runtime, intake, dispatch, inbox_root)
                                check_prepared(manager, bot, source, target, epoch, operation,
                                               gate_root, inbox_root, epoch_root)
                                if panel is not None:
                                    panel.verify()
                                if runtime_config is not None:
                                    runtime_config.verify()
                            def account_check(action):
                                if account_fence is not None:
                                    import t4panel_db_account_fence as accounts
                                    return getattr(accounts, action)(bot, operation, account_fence['socket'], database,
                                        account_fence['accounts'], account_fence['journalRoot'], confirm=verify_local,
                                        panel=panel, runtime=runtime_config)
                            def prepare_capture():
                                verify_local()
                                account_check('fence')
                            held_database = {}
                            @contextmanager
                            def capture_scope():
                                if account_fence is None:
                                    yield
                                    return
                                from t4panel_backup_read_lock import read_lock
                                with read_lock(database, account_fence['socket']) as database_lock:
                                    held_database['lock'] = database_lock
                                    try:
                                        yield
                                    finally:
                                        held_database.clear()
                            def verify():
                                verify_local()
                                account_check('verify')
                                if account_fence is not None:
                                    held_database['lock'].verify()
                            verify_local()
                            result = capture_live(bot, source, target, epoch, operation, key_path, journal, owner,
                                                  worktree, database, credentials, destination, unit=unit,
                                                  expected_agent=expected_agent, fences=fences, required_roots=roots,
                                                  required_zone=source if session_root is not None else None,
                                                  before_publish=verify, after_capture=after_capture,
                                                  before_capture=prepare_capture, capture_scope=capture_scope,
                                                  required_registry=account_fence.get('registry') if panel else None,
                                                  required_socket=account_fence['socket'] if panel else None,
                                                  required_worktree=(runtime_config.parent, bot) if runtime_config else None)
                            result['localFencesHeldDuringCapture'] = True
                            if account_fence is not None:
                                result['dedicatedAccountsFenced'] = True
                                result['databaseTablesReadLocked'] = True
                                if panel is not None:
                                    result['panelBindingVerified'] = True
                                if runtime_config is not None:
                                    result['runtimeConfigMatched'] = True
                            return result
                    finally:
                        os.close(dispatch)
            finally:
                os.close(lock)
    finally:
        os.close(state_fd)
