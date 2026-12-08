#!/usr/bin/env python3
"""Transfer an offline backup and write journal as one verified recovery set."""
import os
from pathlib import Path
import secrets
import shutil
import struct

import t4panel_backup_transfer as backup
import t4panel_recovery_pair as pair
from t4panel_recovery_pair_stages import clean_stages
from t4panel_backup_transfer_auth import _file, _signature, identity
from t4panel_backup_restore import sync_directory
from t4panel_telegram_install_paths import DIR, private_root, publish_new
from t4panel_tls_transport import deadline, receive, send
from t4panel_write_transfer_format import MAX_BYTES


def send_pair(sock, bundle, snapshot, bot, source, target, epoch, operation, key, peer_pin, *,
              timeout=300, prepared=None):
    """The first receipt acknowledges only the backup; the second covers the pair."""
    until = deadline(timeout)
    receipt = prepared if prepared is not None else pair.make(bundle, snapshot, bot, source, target, epoch, operation, key)
    if not isinstance(receipt, bytes) or not 0 < len(receipt) <= pair.MAX_RECEIPT:
        raise ValueError('invalid prepared recovery receipt')
    backup.send_backup(sock, bundle, bot, source, target, epoch, operation, key, peer_pin, timeout=timeout)
    for data in (receipt, snapshot):
        send(sock, struct.pack('!I', len(data)) + data, until)
    if receive(sock, 1, until) != b'\x02':
        raise RuntimeError('complete recovery set storage was not confirmed')
    return {'botId': bot, 'operationId': operation, 'stored': True, 'safeToActivate': False}


def read_frame(sock, limit, until):
    length = struct.unpack('!I', receive(sock, 4, until))[0]
    if not 0 < length <= limit:
        raise ValueError('invalid recovery set frame size')
    return receive(sock, length, until)


def read_pair(directory):
    root = private_root(Path(directory), 0)
    fd = os.open(root, DIR)
    try:
        if sorted(os.listdir(fd)) != ['journal.json', 'pair.json']:
            raise ValueError('incomplete recovery set')
        values = []
        for name, limit in (('pair.json', pair.MAX_RECEIPT), ('journal.json', MAX_BYTES)):
            file, info = _file(fd, name, os.fstat(fd).st_dev, limit)
            try:
                data = os.read(file, limit + 1)
                if len(data) != info.st_size or _signature(os.fstat(file)) != _signature(info):
                    raise ValueError('recovery set changed while reading')
                values.append(data)
            finally:
                os.close(file)
        return tuple(values)
    finally:
        os.close(fd)


def write_file(path, data):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(descriptor, 'wb') as output:
        os.fchmod(output.fileno(), 0o600)
        if output.write(data) != len(data):
            raise OSError('incomplete recovery set write')
        output.flush()
        os.fsync(output.fileno())


def publish(root, final, receipt, snapshot, *, fault=lambda _stage: None):
    stage = root / ('.incoming-' + final.name + '-' + secrets.token_hex(16))
    try:
        stage.mkdir(mode=0o700)
        fault('stage_created')
        tree = stage / 'tree'
        tree.mkdir(mode=0o700)
        fault('tree_created')
        write_file(tree / 'pair.json', receipt)
        fault('receipt_written')
        write_file(tree / 'journal.json', snapshot)
        fault('journal_written')
        sync_directory(tree)
        sync_directory(stage)
        fault('before_publish')
        source = os.open(stage, DIR)
        try:
            target = os.open(root, DIR)
            try:
                try:
                    publish_new(source, target, final.name)
                except FileExistsError:
                    if read_pair(final) != (receipt, snapshot):
                        raise ValueError('recovery set conflicts with an existing set')
                fault('after_publish')
                sync_directory(root)
            finally:
                os.close(target)
        finally:
            os.close(source)
    finally:
        if stage.is_dir():
            shutil.rmtree(stage)


def verify_stored(root, bot, source, target, epoch, operation, key):
    identity(bot, source, target, epoch, operation, key)
    root = private_root(Path(root), 0)
    receipt, snapshot = read_pair(root / f'recovery-pair-{bot}-{operation}')
    bundle = root / f'backup-bundle-{bot}-{operation}'
    return pair.validate(bundle, snapshot, receipt, bot, source, target, epoch, operation, key), snapshot


def receive_pair(sock, destination, bot, source, target, epoch, operation, key, peer_pin, *, timeout=300):
    """Publish the companion only after the transferred backup and journal verify."""
    until = deadline(timeout)
    result = backup.receive_backup(sock, destination, bot, source, target, epoch, operation, key, peer_pin,
                                   timeout=timeout)
    receipt = read_frame(sock, pair.MAX_RECEIPT, until)
    snapshot = read_frame(sock, MAX_BYTES, until)
    root = private_root(Path(destination), 0)
    lock = backup._lock(root, bot)
    try:
        pair.validate(result['path'], snapshot, receipt, bot, source, target, epoch, operation, key)
        final = root / f'recovery-pair-{bot}-{operation}'
        clean_stages(root, final)
        publish(root, final, receipt, snapshot)
        send(sock, b'\x02', until)
        return {'botId': bot, 'operationId': operation, 'path': str(final), 'stored': True, 'safeToActivate': False}
    finally:
        os.close(lock)
