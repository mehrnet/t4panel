#!/usr/bin/env python3
"""Offline pinned-mTLS transfer of authenticated Bot API state archives."""
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import struct

import t4panel_backup_auth as auth
from t4panel_backup_restore import sync_directory
from t4panel_telegram_state_snapshot import BoundedArchive, MAX_ARCHIVE, _key, _private_directory
from t4panel_tls_transport import deadline, peer, receive, receive_file, send, send_file

TAG = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)


class _Pairs(list):
    pass


def _lock(root, bot, owner):
    descriptor = os.open(root / f'telegram-transfer-{bot}.lock',
                         os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError('unsafe Telegram transfer lock')
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _authenticate(path, bot, derived, tag, owner):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as archive:
        info = os.fstat(archive.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_ARCHIVE):
            raise ValueError('unsafe Telegram state archive')
        auth.authenticate(BoundedArchive(archive), bot, derived, tag)


def _root(root, token, owner):
    if token in str(root) or token.split(':', 1)[1] in str(root):
        raise ValueError('invalid Telegram transfer directory')
    return _private_directory(root, owner)


def send_state(sock, archive, bot, token, operation, key, tag, peer_pin, *, owner=0, timeout=300):
    """Send one authenticated archive without publishing bot credentials in metadata."""
    derived = _key(bot, token, operation, key)
    peer(sock, peer_pin)
    until = deadline(timeout)
    archive = Path(archive)
    _root(archive.parent, token, owner)
    if archive.name != f'telegram-state-{bot}-{operation}.tar.gz':
        raise ValueError('invalid Telegram archive name')
    _authenticate(archive, bot, derived, tag, owner)
    header = json.dumps({'kind': 'telegram_state', 'botId': bot, 'operationId': operation, 'tag': tag},
                        separators=(',', ':')).encode()
    send(sock, struct.pack('!I', len(header)) + header, until)
    send_file(sock, archive, owner, MAX_ARCHIVE, until)
    if receive(sock, 1, until) != b'\x01':
        raise RuntimeError('Telegram state storage was not confirmed')
    return {'botId': bot, 'operationId': operation, 'stored': True}


def receive_state(sock, destination, bot, token, operation, key, peer_pin, *, owner=0, timeout=300):
    """Receive and verify an archive; do not extract, install or start the bot."""
    derived = _key(bot, token, operation, key)
    peer(sock, peer_pin)
    until = deadline(timeout)
    root = _root(destination, token, owner)
    size = struct.unpack('!I', receive(sock, 4, until))[0]
    if size > 4096:
        raise ValueError('Telegram state header exceeds limit')
    pairs = json.loads(receive(sock, size, until), object_pairs_hook=_Pairs)
    if not isinstance(pairs, _Pairs) or len(pairs) != 4:
        raise ValueError('invalid Telegram state header')
    header = dict(pairs)
    if (len(header) != 4 or header.get('kind') != 'telegram_state' or header.get('botId') != bot
            or header.get('operationId') != operation or not isinstance(header.get('tag'), str)
            or not TAG.fullmatch(header['tag'])):
        raise ValueError('invalid Telegram state header')
    lock = _lock(root, bot, owner)
    staging = root / ('.telegram-incoming-' + secrets.token_hex(16))
    created = False
    try:
        receive_file(sock, staging, MAX_ARCHIVE, until)
        created = True
        _authenticate(staging, bot, derived, header['tag'], owner)
        final = root / f'telegram-state-{bot}-{operation}.tar.gz'
        if os.path.lexists(final):
            _authenticate(final, bot, derived, header['tag'], owner)
            staging.unlink()
        else:
            os.link(staging, final, follow_symlinks=False)
            staging.unlink()
        sync_directory(root)
        send(sock, b'\x01', until)
        return {'botId': bot, 'operationId': operation, 'stored': True}
    finally:
        if created and os.path.lexists(staging):
            staging.unlink()
        os.close(lock)
