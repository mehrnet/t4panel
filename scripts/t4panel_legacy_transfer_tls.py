#!/usr/bin/env python3
"""Transfer an authenticated legacy inbox and evidence without activation."""
import json
import os
from pathlib import Path
import secrets
import shutil
import struct

import t4panel_legacy_transfer_binding as binding
from t4panel_legacy_inbox_auth import _validate
from t4panel_legacy_inbox_scan import MAX_BYTES
from t4panel_legacy_transfer_files import create_tree, equivalent, names, paths, sync_tree, verify_tree
from t4panel_legacy_transfer_manifest import verified
from t4panel_migration_fence import OPERATION
from t4panel_telegram_install_paths import DIR, private_root, publish_new
from t4panel_tls_transport import deadline, peer, receive, receive_file, send, send_file
from t4panel_update_snapshot import _sync
from t4panel_update_transfer_ledger import _lock
from t4panel_webhook_config import unique_fields


def _identity(bot, operation, epoch, generation, key, owner):
    if os.geteuid() != 0 or owner != 0:
        raise PermissionError('legacy bundle transfer requires root')
    _validate(bot, operation, epoch, key)
    if not isinstance(generation, str) or not OPERATION.fullmatch(generation):
        raise ValueError('invalid legacy source generation')


def send_bundle(sock, inbox, evidence, bot, operation, epoch, generation, key, peer_pin, *, source, target,
                owner=0, timeout=300):
    """Send authenticated private copies and require a durable storage receipt."""
    _identity(bot, operation, epoch, generation, key, owner)
    peer(sock, peer_pin)
    until = deadline(timeout)
    inbox, evidence = Path(inbox), Path(evidence)
    first = verified(inbox, evidence, bot, operation, epoch, generation, key, owner=owner)
    document = first[2]
    header = json.dumps(binding.build(bot, operation, epoch, generation, source, target, key, first),
                        separators=(',', ':')).encode('ascii')
    if len(header) > binding.MAX_ENVELOPE:
        raise ValueError('legacy transfer manifest is too large')
    send(sock, struct.pack('!I', len(header)) + header, until)
    for path, limit in paths(inbox, evidence, document):
        send_file(sock, path, owner, limit, until)
    second = verified(inbox, evidence, bot, operation, epoch, generation, key, owner=owner)
    if not equivalent(first, second):
        raise ValueError('legacy capture changed during transfer')
    if receive(sock, 1, until) != b'\x01':
        raise RuntimeError('legacy transfer storage was not confirmed')
    return {'botId': bot, 'operationId': operation, 'stored': True, 'safeToActivate': False}


def _receive_manifest(sock, until, bot, operation, epoch, generation, source, target, key):
    length = struct.unpack('!I', receive(sock, 4, until))[0]
    if not 0 < length <= binding.MAX_ENVELOPE:
        raise ValueError('legacy transfer manifest size is invalid')
    def reject_constant(_value):
        raise ValueError('invalid legacy transfer manifest JSON')
    document = json.loads(receive(sock, length, until).decode('utf-8'),
                          object_pairs_hook=unique_fields, parse_constant=reject_constant)
    return binding.validate(document, bot, operation, epoch, generation, source, target, key)


def _receive_files(sock, inbox, evidence, document, until):
    total = 0
    for index, (path, limit) in enumerate(paths(inbox, evidence, document)):
        receive_file(sock, path, limit, until)
        if index >= 2:
            total += path.stat().st_size
            if total > MAX_BYTES:
                raise ValueError('legacy transferred inbox exceeds its size limit')


def _publish(stage, root, final, bot, operation, epoch, generation, key, received, *, source, target, owner):
    stage_fd = os.open(stage, DIR)
    try:
        root_fd = os.open(root, DIR)
        try:
            try:
                publish_new(stage_fd, root_fd, final.name)
            except FileExistsError:
                existing = verify_tree(final, bot, operation, epoch, generation, key,
                                       source=source, target=target, owner=owner)
                if not equivalent(received, existing):
                    raise ValueError('legacy transfer conflicts with an existing bundle')
            _sync(root)
        finally:
            os.close(root_fd)
    finally:
        os.close(stage_fd)


def receive_bundle(sock, destination, bot, operation, epoch, generation, key, peer_pin, *, source, target,
                   owner=0, timeout=300):
    """Store and authenticate one bundle; never install or start a bot."""
    _identity(bot, operation, epoch, generation, key, owner)
    peer(sock, peer_pin)
    until = deadline(timeout)
    root = private_root(Path(destination), owner)
    transfer = _receive_manifest(sock, until, bot, operation, epoch, generation, source, target, key)
    document = transfer['manifest']
    lock = _lock(root, bot, owner)
    stage = root / ('.incoming-legacy-' + secrets.token_hex(16))
    try:
        stage.mkdir(mode=0o700)
        tree = stage / 'tree'
        tree.mkdir(mode=0o700)
        inbox, evidence = create_tree(tree, bot, operation)
        _receive_files(sock, inbox, evidence, document, until)
        fd = os.open(tree / 'transfer.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, 'wb') as output:
            output.write(json.dumps(transfer, separators=(',', ':')).encode('ascii'))
            output.flush()
            os.fsync(output.fileno())
        received = verify_tree(tree, bot, operation, epoch, generation, key, source=source, target=target, owner=owner)
        if received[2] != document:
            raise ValueError('received legacy files do not match the manifest')
        sync_tree(tree, inbox, evidence)
        _sync(stage)
        final = root / f'legacy-bundle-{bot}-{operation}'
        _publish(stage, root, final, bot, operation, epoch, generation, key, received,
                 source=source, target=target, owner=owner)
        send(sock, b'\x01', until)
        return {'botId': bot, 'operationId': operation, 'path': str(final), 'stored': True, 'safeToActivate': False}
    finally:
        if stage.is_dir():
            shutil.rmtree(stage)
        os.close(lock)
