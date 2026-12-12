#!/usr/bin/env python3
"""Offline source fencing rehearsal; external writers and Telegram remain unfenced."""
import fcntl
import json
import os
from pathlib import Path
import stat

from t4panel_access_gate import set_denied
from t4panel_access_epoch import _directory as epoch_directory, _read as read_epoch, set_epoch
from t4panel_lifecycle import checked_bot
from t4panel_migration_attestation import ZONE, attest_source
from t4panel_migration_fence import OPERATION, protect
from t4panel_scheduler_control import control_lock
from t4panel_update_intake import paused, set_paused
from t4panel_update_store import _root
from t4panel_update_snapshot import _write
from t4panel_webhook_config import unique_fields


def _gate(bot, root, owner):
    root = Path(root)
    info = root.lstat()
    if (not root.is_absolute() or os.path.realpath(root) != str(root) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != owner or info.st_mode & 0o022):
        raise ValueError('unsafe access gate directory')
    marker = root / (bot + '.denied')
    if not os.path.lexists(marker):
        set_denied(bot, root, True, owner=owner)
    fd = os.open(marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o644 or info.st_size != 0):
            raise ValueError('unsafe access gate marker')
        os.fsync(fd)
    finally:
        os.close(fd)
    _sync(root)


def _sync(root):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _mutation(bot, root, owner):
    root = Path(root)
    info = root.lstat()
    if (not root.is_absolute() or os.path.realpath(root) != str(root) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != owner or info.st_mode & 0o022):
        raise ValueError('unsafe mutation fence directory')
    fd = os.open(root / (bot + '.lock'), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o640):
            raise ValueError('unsafe mutation fence lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _intent(manager, bot, source, target, epoch, expected_epoch, operation):
    path = manager.state_root / (bot + '.migration-intent')
    record = {'schema': 1, 'botId': bot, 'source': source, 'target': target,
              'epoch': epoch, 'expectedEpoch': expected_epoch, 'operation': operation}
    content = (json.dumps(record, separators=(',', ':')) + '\n').encode()
    with control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        operation_lock = manager._operation_lock(bot, blocking=False)
        try:
            state = manager.state(bot)
            if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
                raise RuntimeError('source is not stopped and fenced')
            with manager._wait_for_drain(bot, 0):
                if not os.path.lexists(path):
                    _write(path, content)
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
                try:
                    info = os.fstat(fd)
                    if (not stat.S_ISREG(info.st_mode) or info.st_uid != manager.root_uid
                            or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
                        raise ValueError('unsafe migration intent')
                    observed = json.loads(os.read(fd, 4097), object_pairs_hook=unique_fields)
                    if (observed != record or type(observed.get('schema')) is not int
                            or type(observed.get('epoch')) is not int
                            or type(observed.get('expectedEpoch')) is not int):
                        raise ValueError('migration intent belongs to another operation')
                    os.fsync(fd)
                finally:
                    os.close(fd)
                _sync(manager.state_root)
        finally:
            os.close(operation_lock)


def prepare(manager, bot, source, target, epoch, operation, key, gate_root, mutation_root, inbox_root,
            epoch_root, expected_epoch):
    """Deny new owner access, drain agent writes, pause intake and fence restart.

    Failures retain any fences already installed. This primitive assumes the
    agent actually uses these roots; direct writers and Telegram's queue are not
    covered. Never interpret its runtime-only proof as full migration readiness.
    """
    checked_bot(bot)
    if (not isinstance(source, str) or not ZONE.fullmatch(source)
            or not isinstance(target, str) or not ZONE.fullmatch(target) or source == target
            or type(epoch) is not int or not 1 <= epoch <= 9_007_199_254_740_991
            or type(expected_epoch) is not int or expected_epoch < 1 or epoch != expected_epoch + 1
            or not isinstance(operation, str) or not OPERATION.fullmatch(operation)
            or not isinstance(key, bytes) or not 32 <= len(key) <= 64):
        raise ValueError('invalid source fence request')
    owner = manager.root_uid
    inbox_root = _root(inbox_root, owner)
    epoch_root = epoch_directory(epoch_root, owner)
    current_epoch = read_epoch(epoch_root / (bot + '.epoch'), owner)
    if current_epoch not in (expected_epoch, epoch):
        raise RuntimeError('source access epoch is stale or unprovisioned')
    if current_epoch == epoch and not os.path.lexists(manager.state_root / (bot + '.migration-intent')):
        raise RuntimeError('advanced source epoch has no matching migration intent')
    state = manager.state(bot)
    if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
        raise RuntimeError('source is not stopped and fenced')
    marker = manager.state_root / (bot + '.migration-fence')
    if os.path.lexists(marker):
        attest_source(manager, bot, source, target, epoch, operation, key)
    _intent(manager, bot, source, target, epoch, expected_epoch, operation)
    with control_lock(bot, root=manager.state_root, owner=owner):
        _gate(bot, gate_root, owner)
    mutation = _mutation(bot, mutation_root, owner)
    try:
        if read_epoch(epoch_root / (bot + '.epoch'), owner) == expected_epoch:
            set_epoch(bot, epoch_root, expected_epoch, epoch, owner=owner)
        if read_epoch(epoch_root / (bot + '.epoch'), owner) != epoch:
            raise RuntimeError('source access epoch changed')
        _sync(epoch_root)
        set_paused(bot, inbox_root, True, owner=owner)
        if not paused(bot, inbox_root, owner=owner):
            raise RuntimeError('update intake did not pause')
        _sync(inbox_root)
        if not os.path.lexists(marker):
            protect(manager, bot, epoch, operation)
        return attest_source(manager, bot, source, target, epoch, operation, key)
    finally:
        os.close(mutation)
