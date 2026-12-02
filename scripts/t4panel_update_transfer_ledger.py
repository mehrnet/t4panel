#!/usr/bin/env python3
"""Durable replay guard for authenticated offline update transfers."""
import fcntl
import json
import os
import stat

from t4panel_lifecycle import checked_bot
from t4panel_update_snapshot import _directory, _sync, _write
from t4panel_update_snapshot_auth import TRANSFER, authenticate
from t4panel_update_restore import restore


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
        stem = f'{bot}-{transfer_id}'
        pending, complete = root / (stem + '.pending'), root / (stem + '.complete')
        if os.path.lexists(pending) or os.path.lexists(complete):
            raise FileExistsError('update transfer ID was already used or needs reconciliation')
        document = {'schema': 1, 'botId': bot, 'transferId': transfer_id, 'tag': tag}
        _write(pending, (json.dumps(document, separators=(',', ':')) + '\n').encode())
        _sync(root)
        result = restore(bot, snapshot, destination, manager, timeout=timeout)
        _write(complete, b'completed\n')
        _sync(root)
        return result
    finally:
        os.close(lock)
