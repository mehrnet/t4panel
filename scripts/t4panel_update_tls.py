#!/usr/bin/env python3
"""Offline mTLS snapshot transport candidate; stores snapshots without activation.

Callers must bound the TLS handshake before passing the authenticated socket.
"""
import json
import os
import secrets
import shutil
import struct

from t4panel_lifecycle import checked_bot
from t4panel_tls_transport import (deadline as _deadline, peer as _peer, receive as _receive,
                                   receive_file as _receive_file, send as _send, send_file as _send_file)
from t4panel_update_snapshot import _directory, _sync
from t4panel_update_snapshot_auth import TAG, TRANSFER, authenticate
from t4panel_update_transfer_ledger import _lock
from t4panel_webhook_config import unique_fields

MAX_DATABASE = 2 * 1024 * 1024 * 1024
def _names(bot):
    return ('manifest.json', f'updates-{bot}.sqlite3', f'updates-{bot}.seal')


def send_snapshot(sock, snapshot, bot, transfer_id, key, tag, peer, *, owner=0, timeout=300):
    """Send authenticated snapshot bytes and require a durable-storage receipt."""
    checked_bot(bot)
    _peer(sock, peer)
    deadline = _deadline(timeout)
    root = _directory(snapshot, owner)
    authenticate(bot, root, transfer_id, key, tag, owner=owner)
    header = json.dumps({'botId': bot, 'transferId': transfer_id, 'tag': tag}, separators=(',', ':')).encode()
    _send(sock, struct.pack('!I', len(header)) + header, deadline)
    for name, limit in zip(_names(bot), (4096, MAX_DATABASE, 65), strict=True):
        _send_file(sock, root / name, owner, limit, deadline)
    receipt = _receive(sock, 1, deadline)
    if receipt != b'\x01':
        raise RuntimeError('snapshot storage was not confirmed')
    return {'botId': bot, 'transferId': transfer_id, 'stored': True}


def receive_snapshot(sock, destination, expected_bot, key, peer, *, owner=0, timeout=300):
    """Store and authenticate one snapshot, without restoring or starting it."""
    checked_bot(expected_bot)
    _peer(sock, peer)
    deadline = _deadline(timeout)
    root = _directory(destination, owner)
    size = struct.unpack('!I', _receive(sock, 4, deadline))[0]
    if size > 4096:
        raise ValueError('snapshot header exceeds limit')
    header = json.loads(_receive(sock, size, deadline), object_pairs_hook=unique_fields)
    if (not isinstance(header, dict) or set(header) != {'botId', 'transferId', 'tag'}
            or header['botId'] != expected_bot or not isinstance(header['transferId'], str)
            or not TRANSFER.fullmatch(header['transferId']) or not isinstance(header['tag'], str)
            or not TAG.fullmatch(header['tag'])):
        raise ValueError('invalid snapshot transfer header')
    transfer, tag = header['transferId'], header['tag']
    lock = _lock(root, expected_bot, owner)
    staging = root / ('.incoming-' + secrets.token_hex(16))
    created = False
    try:
        staging.mkdir(mode=0o700)
        created = True
        for name, limit in zip(_names(expected_bot), (4096, MAX_DATABASE, 65), strict=True):
            _receive_file(sock, staging / name, limit, deadline)
        authenticate(expected_bot, staging, transfer, key, tag, owner=owner)
        _sync(staging)
        final = root / f'updates-{expected_bot}-{transfer}'
        if os.path.lexists(final):
            authenticate(expected_bot, final, transfer, key, tag, owner=owner)
            shutil.rmtree(staging)
        else:
            os.rename(staging, final)
        _sync(root)
        _send(sock, b'\x01', deadline)
        return {'botId': expected_bot, 'transferId': transfer, 'path': str(final), 'stored': True}
    finally:
        if created and staging.is_dir():
            shutil.rmtree(staging)
        os.close(lock)
