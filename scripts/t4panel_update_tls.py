#!/usr/bin/env python3
"""Offline mTLS snapshot transport candidate; stores snapshots without activation.

Callers must bound the TLS handshake before passing the authenticated socket.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import ssl
import stat
import struct
import time

from t4panel_lifecycle import checked_bot
from t4panel_update_restore import _file
from t4panel_update_snapshot import _directory, _sync
from t4panel_update_snapshot_auth import TAG, TRANSFER, authenticate
from t4panel_update_transfer_ledger import _lock
from t4panel_webhook_config import unique_fields

MAX_DATABASE = 2 * 1024 * 1024 * 1024
HASH = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)


def _peer(sock, expected):
    if (not isinstance(sock, ssl.SSLSocket) or sock.context.verify_mode != ssl.CERT_REQUIRED
            or not isinstance(expected, str) or not HASH.fullmatch(expected)):
        raise ValueError('authenticated TLS and pinned peer are required')
    certificate = sock.getpeercert(binary_form=True)
    if not certificate or not hmac.compare_digest(hashlib.sha256(certificate).hexdigest(), expected):
        raise ValueError('TLS peer identity mismatch')


def _deadline(timeout):
    if type(timeout) not in (int, float) or not 1 <= timeout <= 900:
        raise ValueError('invalid transfer timeout')
    return time.monotonic() + timeout


def _timeout(sock, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('snapshot transfer timed out')
    sock.settimeout(min(remaining, 15))


def _receive(sock, count, deadline):
    data = bytearray()
    while len(data) < count:
        _timeout(sock, deadline)
        chunk = sock.recv(min(count - len(data), 1024 * 1024))
        if not chunk:
            raise EOFError('snapshot transfer interrupted')
        data.extend(chunk)
    return bytes(data)


def _send(sock, data, deadline):
    view = memoryview(data)
    while view:
        _timeout(sock, deadline)
        count = sock.send(view)
        if count <= 0:
            raise EOFError('snapshot transfer interrupted')
        view = view[count:]


def _names(bot):
    return ('manifest.json', f'updates-{bot}.sqlite3', f'updates-{bot}.seal')


def _send_file(sock, path, owner, limit, deadline):
    _file(path, owner, limit)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        size = info.st_size
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or size > limit):
            raise ValueError('snapshot file exceeds transfer limit')
        _send(sock, struct.pack('!Q', size), deadline)
        remaining = size
        while remaining:
            chunk = os.read(descriptor, min(remaining, 1024 * 1024))
            if not chunk:
                raise EOFError('snapshot changed during transfer')
            _send(sock, chunk, deadline)
            remaining -= len(chunk)
    finally:
        os.close(descriptor)


def _receive_file(sock, path, limit, deadline):
    size = struct.unpack('!Q', _receive(sock, 8, deadline))[0]
    if size > limit:
        raise ValueError('snapshot file exceeds transfer limit')
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        remaining = size
        while remaining:
            content = _receive(sock, min(remaining, 1024 * 1024), deadline)
            view = memoryview(content)
            while view:
                written = os.write(descriptor, view)
                if written <= 0:
                    raise OSError('incomplete snapshot write')
                view = view[written:]
            remaining -= len(content)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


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
