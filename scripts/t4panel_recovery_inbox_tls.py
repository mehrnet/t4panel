#!/usr/bin/env python3
"""Transfer an authenticated recovery and inbox set over pinned mutual TLS."""
import hmac
import os
from pathlib import Path
import secrets
import struct

import t4panel_backup_transfer as backup
from t4panel_lifecycle import checked_bot
from t4panel_recovery_capture import publish, read_input
from t4panel_recovery_inbox import validate_receipt, verify_set
from t4panel_recovery_inbox_stages import clean_stages, files
from t4panel_recovery_pair_tls import read_frame, write_file
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_tls_transport import deadline, peer, receive, receive_file, send, send_file
from t4panel_update_snapshot import _sync
from t4panel_write_transfer_format import identity


def components(bot):
    layout = files(bot)
    return [('recovery/backup/receipt.json', layout['recovery']['backup']['receipt.json']),
            ('recovery/backup/backup.tar.gz', layout['recovery']['backup']['backup.tar.gz']),
            ('recovery/pair.json', layout['recovery']['pair.json']),
            ('recovery/journal.json', layout['recovery']['journal.json']),
            ('inbox/manifest.json', layout['inbox']['manifest.json']),
            (f'inbox/updates-{bot}.sqlite3', layout['inbox'][f'updates-{bot}.sqlite3']),
            (f'inbox/updates-{bot}.seal', layout['inbox'][f'updates-{bot}.seal'])]


def read_receipt(root):
    directory = os.open(root, DIR)
    try:
        return read_input(directory, 'set.json', 4096)
    finally:
        os.close(directory)


def send_set(sock, source_dir, bot, source, target, epoch, operation, key, peer_pin, *, timeout=300):
    checked_bot(bot)
    identity(bot, source, target, epoch, operation, key)
    peer(sock, peer_pin)
    until = deadline(timeout)
    root = private_root(Path(source_dir), 0)
    verify_set(root, bot, source, target, epoch, operation, key)
    receipt = read_receipt(root)
    validate_receipt(receipt, bot, source, target, epoch, operation, key)
    send(sock, struct.pack('!I', len(receipt)) + receipt, until)
    ready = receive(sock, 1, until)
    if ready == b'\x02':
        return {'botId': bot, 'operationId': operation, 'stored': True, 'reused': True, 'safeToActivate': False}
    if ready != b'\x01':
        raise RuntimeError('recovery set receiver is not ready')
    for path, limit in components(bot):
        send_file(sock, root / path, 0, limit, until)
    if receive(sock, 1, until) != b'\x03':
        raise RuntimeError('complete recovery set storage was not confirmed')
    return {'botId': bot, 'operationId': operation, 'stored': True, 'reused': False, 'safeToActivate': False}


def prepare_stage(root, bot, operation, receipt):
    stage = root / (f'.incoming-recovery-inbox-{bot}-{operation}-' + secrets.token_hex(16))
    stage.mkdir(mode=0o700)
    tree = stage / 'tree'
    tree.mkdir(mode=0o700)
    (tree / 'recovery').mkdir(mode=0o700)
    (tree / 'recovery' / 'backup').mkdir(mode=0o700)
    (tree / 'inbox').mkdir(mode=0o700)
    write_file(tree / 'set.json', receipt)
    return stage, tree


def receive_set(sock, destination, bot, source, target, epoch, operation, key, peer_pin, *,
                timeout=300, fault=lambda _stage: None):
    checked_bot(bot)
    identity(bot, source, target, epoch, operation, key)
    peer(sock, peer_pin)
    until = deadline(timeout)
    receipt = read_frame(sock, 4096, until)
    validate_receipt(receipt, bot, source, target, epoch, operation, key)
    root = private_root(Path(destination), 0)
    final = root / f'recovery-inbox-{bot}-{operation}'
    lock = backup._lock(root, bot)
    try:
        clean_stages(root, bot, operation)
        if os.path.lexists(final):
            verify_set(final, bot, source, target, epoch, operation, key)
            if not hmac.compare_digest(receipt, read_receipt(final)):
                raise ValueError('recovery set conflicts with the stored operation')
            send(sock, b'\x02', until)
            return {'botId': bot, 'operationId': operation, 'path': str(final), 'stored': True,
                    'reused': True, 'safeToActivate': False}
        stage, tree = prepare_stage(root, bot, operation, receipt)
        fault('stage_prepared')
        send(sock, b'\x01', until)
        for index, (path, limit) in enumerate(components(bot)):
            receive_file(sock, tree / path, limit, until)
            if index == 0:
                fault('first_component')
        verify_set(tree, bot, source, target, epoch, operation, key)
        for path in (tree / 'recovery' / 'backup', tree / 'recovery', tree / 'inbox', tree, stage):
            _sync(path)
        fault('before_publish')
        publish(stage, root, final)
        fault('after_publish')
        send(sock, b'\x03', until)
        return {'botId': bot, 'operationId': operation, 'path': str(final), 'stored': True,
                'reused': False, 'safeToActivate': False}
    finally:
        try:
            clean_stages(root, bot, operation)
        finally:
            os.close(lock)
