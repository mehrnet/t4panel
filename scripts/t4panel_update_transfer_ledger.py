#!/usr/bin/env python3
"""Durable replay guard for authenticated offline update transfers."""
import fcntl
import json
import os
import re
import stat

from t4panel_lifecycle import checked_bot
from t4panel_update_snapshot import _directory, _sync, _write
from t4panel_update_snapshot_auth import TRANSFER, authenticate
from t4panel_update_restore import restore


def unresolved(root, bot, owner):
    pattern = re.compile(re.escape(bot) + r'-([0-9a-f]{32})(\.pending|\.rollback-pending)\Z', re.ASCII)
    completed = False
    for index, path in enumerate(root.iterdir()):
        if index >= 100000:
            raise RuntimeError('update transfer ledger is too large to inspect')
        match = pattern.fullmatch(path.name)
        if match is None:
            continue
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
            raise ValueError('unsafe update transfer record')
        suffix = '.complete' if match.group(2) == '.pending' else '.rollback-complete'
        complete = root / (bot + '-' + match.group(1) + suffix)
        try:
            descriptor = os.open(complete, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        except FileNotFoundError:
            return True
        try:
            info = os.fstat(descriptor)
            valid = (b'completed\n', b'aborted\n') if match.group(2) == '.rollback-pending' else (b'completed\n',)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or os.read(descriptor, 11) not in valid):
                raise ValueError('unsafe update transfer completion')
        finally:
            os.close(descriptor)
        completed = True
    # A previous process may have written a completion but failed to sync its
    # directory. Do not start a later transfer until that record is durable.
    if completed:
        _sync(root)
    return False


def _lock(root, bot, owner):
    fd = os.open(root / f'transfer-{bot}.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600):
        os.close(fd)
        raise ValueError('unsafe update transfer lock')
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        os.close(fd)
        raise
    return fd


def restore_once(bot, snapshot, destination, manager, transfer_id, key, tag, ledger_root, *, timeout=0):
    """Consume one authenticated transfer ID before restoring, leaving failures pending."""
    checked_bot(bot)
    if not isinstance(transfer_id, str) or not TRANSFER.fullmatch(transfer_id):
        raise ValueError('invalid update transfer ID')
    owner = manager.root_uid
    root = _directory(ledger_root, owner)
    authenticate(bot, snapshot, transfer_id, key, tag, owner=owner)
    lock = _lock(root, bot, owner)
    try:
        if unresolved(root, bot, owner):
            raise RuntimeError('another update transfer needs reconciliation')
        stem = f'{bot}-{transfer_id}'
        pending, complete = root / (stem + '.pending'), root / (stem + '.complete')
        if os.path.lexists(pending) or os.path.lexists(complete):
            raise FileExistsError('update transfer ID was already used or needs reconciliation')
        target = _directory(destination, owner)
        if (os.path.lexists(target / f'updates-{bot}.sqlite3')
                or os.path.lexists(target / f'updates-{bot}.seal')):
            raise FileExistsError('update inbox already exists')
        document = {'schema': 1, 'botId': bot, 'transferId': transfer_id, 'tag': tag}
        _write(pending, (json.dumps(document, separators=(',', ':')) + '\n').encode())
        _sync(root)
        result = restore(bot, snapshot, destination, manager, timeout=timeout)
        _write(complete, b'completed\n')
        _sync(root)
        return result
    finally:
        os.close(lock)
