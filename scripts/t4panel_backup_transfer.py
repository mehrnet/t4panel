#!/usr/bin/env python3
"""Move an authenticated offline backup over pinned mTLS without restoring it."""
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import struct
import time

import t4panel_backup_auth as backup_auth
from t4panel_backup_restore import sync_directory
from t4panel_backup_transfer_auth import _file, _signature, header, identity, read_receipt, validate, verify_bundle
from t4panel_telegram_install_paths import DIR, private_root, publish_new
from t4panel_tls_transport import deadline, peer, receive, receive_file, send, send_file
from t4panel_webhook_config import unique_fields


def send_backup(sock, bundle, bot, source, target, epoch, operation, key, peer_pin, *, timeout=300):
    identity(bot, source, target, epoch, operation, key)
    peer(sock, peer_pin)
    until = deadline(timeout)
    root = private_root(Path(bundle), 0)
    tag = read_receipt(root, bot)
    document = header(bot, source, target, epoch, operation, tag, key)
    content = json.dumps(document, separators=(',', ':')).encode('ascii')
    send(sock, struct.pack('!I', len(content)) + content, until)
    send_file(sock, root / 'receipt.json', 0, 4096, until)
    _send_archive(sock, root, bot, key, tag, until)
    if _storage_receipt(sock, until) != b'\x01':
        raise RuntimeError('backup storage was not confirmed')
    return {'botId': bot, 'operationId': operation, 'stored': True, 'safeToActivate': False}


def _send_archive(sock, root, bot, key, expected, until):
    directory = os.open(root, DIR)
    try:
        fd, before = _file(directory, 'backup.tar.gz', os.fstat(directory).st_dev, backup_auth.MAX_ARCHIVE)
        try:
            mac = hmac.new(key, backup_auth.DOMAIN + bot.encode('ascii') + b'\x00', hashlib.sha256)
            send(sock, struct.pack('!Q', before.st_size), until)
            remaining = before.st_size
            while remaining:
                chunk = os.read(fd, min(remaining, 1024 * 1024))
                if not chunk:
                    raise EOFError('backup changed during transfer')
                mac.update(chunk)
                send(sock, chunk, until)
                remaining -= len(chunk)
            if _signature(os.fstat(fd)) != _signature(before) or not hmac.compare_digest(mac.hexdigest(), expected):
                raise ValueError('backup changed or failed authentication during transfer')
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def _storage_receipt(sock, until):
    remaining = until - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('backup transfer timed out')
    sock.settimeout(remaining)
    return sock.recv(1)


def _lock(root, bot):
    fd = os.open(root / ('.backup-transfer-' + bot + '.lock'),
                 os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_dev != root.stat().st_dev):
            raise ValueError('unsafe backup transfer lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_header(sock, until, bot, source, target, epoch, operation, key):
    length = struct.unpack('!I', receive(sock, 4, until))[0]
    if not 0 < length <= 4096:
        raise ValueError('invalid backup transfer header size')
    def reject_constant(_value):
        raise ValueError('invalid backup transfer header')
    value = json.loads(receive(sock, length, until).decode('utf-8'),
                       object_pairs_hook=unique_fields, parse_constant=reject_constant)
    return validate(value, bot, source, target, epoch, operation, key)


def _received(root, bot, source, target, epoch, operation, key):
    tag = verify_bundle(root, bot, key, transferred=True)
    directory = os.open(root, DIR)
    try:
        fd, before = _file(directory, 'transfer.json', os.fstat(directory).st_dev, 4096)
        try:
            content = os.read(fd, 4097)
            if len(content) != before.st_size or _signature(os.fstat(fd)) != _signature(before):
                raise ValueError('backup transfer metadata changed')
        finally:
            os.close(fd)
    finally:
        os.close(directory)
    document = validate(json.loads(content, object_pairs_hook=unique_fields), bot, source, target, epoch, operation, key)
    if not hmac.compare_digest(tag, document['backupTag']):
        raise ValueError('backup contents do not match transfer metadata')
    return tag


def _publish(stage, root, final, bot, source_zone, target_zone, epoch, operation, key, expected):
    source = os.open(stage, DIR)
    try:
        target = os.open(root, DIR)
        try:
            try:
                publish_new(source, target, final.name)
            except FileExistsError:
                existing = _received(final, bot, source_zone, target_zone, epoch, operation, key)
                if not hmac.compare_digest(existing, expected):
                    raise ValueError('backup transfer conflicts with an existing bundle')
            sync_directory(root)
        finally:
            os.close(target)
    finally:
        os.close(source)


def receive_backup(sock, destination, bot, source, target, epoch, operation, key, peer_pin, *, timeout=300):
    """Store and authenticate one bundle; leave restore and activation to separate steps."""
    identity(bot, source, target, epoch, operation, key)
    peer(sock, peer_pin)
    until = deadline(timeout)
    root = private_root(Path(destination), 0)
    document = _read_header(sock, until, bot, source, target, epoch, operation, key)
    lock = _lock(root, bot)
    stage = root / ('.incoming-backup-' + secrets.token_hex(16))
    try:
        stage.mkdir(mode=0o700)
        tree = stage / 'tree'
        tree.mkdir(mode=0o700)
        receive_file(sock, tree / 'receipt.json', 4096, until)
        receive_file(sock, tree / 'backup.tar.gz', backup_auth.MAX_ARCHIVE, until)
        fd = os.open(tree / 'transfer.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, 'wb') as output:
            output.write(json.dumps(document, separators=(',', ':')).encode('ascii'))
            output.flush()
            os.fsync(output.fileno())
        tag = _received(tree, bot, source, target, epoch, operation, key)
        sync_directory(tree)
        sync_directory(stage)
        final = root / f'backup-bundle-{bot}-{operation}'
        _publish(stage, root, final, bot, source, target, epoch, operation, key, tag)
        send(sock, b'\x01', until)
        return {'botId': bot, 'operationId': operation, 'path': str(final), 'stored': True, 'safeToActivate': False}
    finally:
        if stage.is_dir():
            shutil.rmtree(stage)
        os.close(lock)
