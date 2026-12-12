#!/usr/bin/env python3
"""Transfer a coordinated closed recovery set over pinned mutual TLS."""
import hmac
import os
from pathlib import Path
import secrets
import struct

from t4panel_backup_transfer import _lock
from t4panel_recovery_capture import publish
from t4panel_recovery_closed_stages import clean
from t4panel_recovery_closed_verify import validate, verify
from t4panel_recovery_inbox_tls import components, read_frame
from t4panel_recovery_workspace_verify import read_private
from t4panel_telegram_install_paths import private_root
from t4panel_telegram_state_snapshot import MAX_ARCHIVE, _key
from t4panel_telegram_state_tls import _root
from t4panel_tls_transport import deadline, peer, receive, receive_file, send, send_file
from t4panel_update_snapshot import _sync, _write


def paths(bot, operation, *, sessions=False):
    result = [('source/set.json', 4096)] + [('source/' + name, limit) for name, limit in components(bot)] + [
        (f'telegram/telegram-state-{bot}-{operation}.tar.gz', MAX_ARCHIVE)]
    return result + [('session.json', 4096)] if sessions else result


def send_closed(sock, path, bot, source, target, epoch, operation, key, token, peer_pin, *, timeout=300):
    root = private_root(Path(path), 0)
    _root(root, token, 0)
    _key(bot, token, operation, key)
    peer(sock, peer_pin)
    until = deadline(timeout)
    verify(root, bot, source, target, epoch, operation, key, token)
    saved = read_private(root, 'closed.json', 4096)
    header = validate(saved, bot, source, target, epoch, operation, key)
    send(sock, struct.pack('!I', len(saved)) + saved, until)
    reply = receive(sock, 1, until)
    if reply == b'\x02':
        return {'botId': bot, 'operationId': operation, 'stored': True, 'reused': True, 'safeToActivate': False}
    if reply != b'\x01':
        raise RuntimeError('closed recovery receiver is not ready')
    for name, limit in paths(bot, operation, sessions=header['schema'] == 2):
        send_file(sock, root / name, 0, limit, until)
    if receive(sock, 1, until) != b'\x03':
        raise RuntimeError('closed recovery storage was not confirmed')
    return {'botId': bot, 'operationId': operation, 'stored': True, 'reused': False, 'safeToActivate': False}


def make_stage(root, bot, operation, saved):
    stage = root / (f'.incoming-closed-{bot}-{operation}-' + secrets.token_hex(16))
    stage.mkdir(mode=0o700)
    tree = stage / 'tree'
    tree.mkdir(mode=0o700)
    for name in ('source', 'source/recovery', 'source/recovery/backup', 'source/inbox', 'telegram'):
        (tree / name).mkdir(mode=0o700)
    _write(tree / 'closed.json', saved)
    return stage, tree


def receive_closed(sock, destination, bot, source, target, epoch, operation, key, token, peer_pin, *,
                   timeout=300, fault=lambda _stage: None):
    _key(bot, token, operation, key)
    peer(sock, peer_pin)
    until = deadline(timeout)
    saved = read_frame(sock, 4096, until)
    header = validate(saved, bot, source, target, epoch, operation, key)
    root = private_root(Path(destination), 0)
    _root(root, token, 0)
    final = root / f'closed-recovery-{bot}-{operation}'
    lock = _lock(root, bot)
    try:
        clean(root, bot, operation)
        if os.path.lexists(final):
            verify(final, bot, source, target, epoch, operation, key, token)
            if not hmac.compare_digest(saved, read_private(final, 'closed.json', 4096)):
                raise ValueError('closed recovery conflicts with the stored operation')
            send(sock, b'\x02', until)
            return {'botId': bot, 'operationId': operation, 'path': str(final), 'stored': True,
                    'reused': True, 'safeToActivate': False}
        stage, tree = make_stage(root, bot, operation, saved)
        fault('stage_prepared')
        send(sock, b'\x01', until)
        for index, (name, limit) in enumerate(paths(bot, operation, sessions=header['schema'] == 2)):
            receive_file(sock, tree / name, limit, until)
            if index == 0:
                fault('first_component')
        verify(tree, bot, source, target, epoch, operation, key, token)
        for path in (tree / 'source' / 'recovery' / 'backup', tree / 'source' / 'recovery',
                     tree / 'source' / 'inbox', tree / 'source', tree / 'telegram', tree, stage):
            _sync(path)
        fault('before_publish')
        publish(stage, root, final)
        fault('after_publish')
        send(sock, b'\x03', until)
        return {'botId': bot, 'operationId': operation, 'path': str(final), 'stored': True,
                'reused': False, 'safeToActivate': False}
    finally:
        try:
            clean(root, bot, operation)
        finally:
            os.close(lock)
