#!/usr/bin/env python3
"""Exercise offline backup transport with synthetic archives and real mutual TLS."""
import importlib.util
import json
import os
from pathlib import Path
import struct
import tempfile
from unittest.mock import patch

import t4panel_backup_auth as auth
import t4panel_backup_build as build
import t4panel_backup_transfer as transport
from t4panel_backup_transfer_auth import header
from t4panel_backup_transfer import receive_backup, send_backup

BOT, SOURCE, TARGET = '8863203143', 'pizza', 'pasta'
OPERATION, EPOCH, KEY = 'c' * 32, 2, b'k' * 32


def module(filename):
    spec = importlib.util.spec_from_file_location('backup_tls_fixture', Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


TLS = module('test-tls-fixture.py')


def fixture(root, suffix='one'):
    tree, backup = root / ('tree-' + suffix), root / ('backup-' + suffix)
    tree.mkdir(mode=0o700)
    backup.mkdir(mode=0o700)
    (tree / 'config.php').write_text('private ' + suffix)
    sql = root / ('sql-' + suffix)
    sql.write_text('SELECT 1;\n')
    build.build(BOT, tree, sql, backup / 'backup.tar.gz', database='source_db')
    with (backup / 'backup.tar.gz').open('rb') as archive:
        tag = auth.signature(archive, BOT, KEY)
    (backup / 'receipt.json').write_text(json.dumps({'schema': 1, 'botId': BOT, 'algorithm': 'hmac-sha256', 'tag': tag}))
    (backup / 'receipt.json').chmod(0o600)
    return backup


def exchange(server, client, pins, destination, backup, *, key=KEY, receiver_key=KEY,
             client_pin=None, server_pin=None, epoch=EPOCH, receiver_epoch=EPOCH, bot=BOT):
    return TLS.exchange(server, client,
        lambda secure: send_backup(secure, backup, BOT, SOURCE, TARGET, epoch, OPERATION, key,
                                   client_pin or pins[0], timeout=10),
        lambda secure: receive_backup(secure, destination, bot, SOURCE, TARGET, receiver_epoch, OPERATION,
                                      receiver_key, server_pin or pins[1], timeout=10))


def assert_stored(sent, received):
    if isinstance(sent, Exception) or isinstance(received, Exception):
        raise AssertionError(f'backup transfer failed: {sent!r}; {received!r}')
    assert sent['stored'] and received['stored'] and not sent['safeToActivate'] and not received['safeToActivate']
    return Path(received['path'])


def transfer_fixture(root, backup, *, destination_name='transferred'):
    certs, destination = root / (destination_name + '-certs'), root / destination_name
    certs.mkdir(mode=0o700)
    destination.mkdir(mode=0o700)
    server, client, pins = TLS.certificates(certs)
    sent, received = exchange(server, client, pins, destination, backup)
    return assert_stored(sent, received)


def reject_inputs(server, client, pins, destination, backup):
    for kwargs in ({'client_pin': '0' * 64}, {'server_pin': '0' * 64}, {'key': b'x' * 32},
                   {'receiver_key': b'x' * 32}, {'receiver_epoch': 3}, {'bot': '8973044179'}):
        sent, received = exchange(server, client, pins, destination, backup, **kwargs)
        assert isinstance(sent, Exception) and isinstance(received, Exception)


def reject_partial(server, client, pins, destination, backup):
    tag = transport.read_receipt(backup, BOT)
    document = header(BOT, SOURCE, TARGET, EPOCH, OPERATION, tag, KEY)
    content = json.dumps(document, separators=(',', ':')).encode()
    sent, received = TLS.exchange(server, client,
        lambda secure: secure.sendall(struct.pack('!I', len(content)) + content + struct.pack('!Q', 300) + b'partial'),
        lambda secure: receive_backup(secure, destination, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, pins[1], timeout=10))
    assert isinstance(received, Exception), repr(sent)
    assert not any(path.name.startswith('.incoming-backup-') for path in destination.iterdir())
    sent, received = TLS.exchange(server, client,
        lambda secure: secure.sendall(struct.pack('!I', 4097)),
        lambda secure: receive_backup(secure, destination, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, pins[1], timeout=10))
    assert isinstance(received, ValueError), repr(sent)


def run():
    if os.geteuid() != 0:
        raise RuntimeError('backup transfer fixture requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-backup-transfer-') as name:
        root = Path(name)
        backup, other = fixture(root), fixture(root, 'two')
        certs, destination, lost = (root / part for part in ('certs', 'destination', 'lost'))
        for directory in (certs, destination, lost):
            directory.mkdir(mode=0o700)
        server, client, pins = TLS.certificates(certs)
        final = assert_stored(*exchange(server, client, pins, destination, backup))
        assert sorted(path.name for path in final.iterdir()) == ['backup.tar.gz', 'receipt.json', 'transfer.json']
        assert assert_stored(*exchange(server, client, pins, destination, backup)) == final
        reject_inputs(server, client, pins, destination, backup)
        sent, received = exchange(server, client, pins, destination, other)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        sent, received = exchange(server, client, pins, destination, backup, epoch=3, receiver_epoch=3)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        reject_partial(server, client, pins, lost, backup)
        def drop_receipt(sock, data, until):
            if data == b'\x01':
                raise OSError('synthetic lost receipt')
            return send_original(sock, data, until)
        send_original = transport.send
        with patch.object(transport, 'send', side_effect=drop_receipt):
            sent, received = exchange(server, client, pins, lost, backup)
        assert isinstance(sent, Exception) and isinstance(received, OSError)
        assert_stored(*exchange(server, client, pins, lost, backup))
        with (backup / 'backup.tar.gz').open('ab') as archive:
            archive.write(b'tampered')
        sent, received = exchange(server, client, pins, lost, backup)
        assert isinstance(sent, Exception) and isinstance(received, Exception)
        assert not any(path.name.startswith('.incoming-backup-') for path in lost.iterdir())
    print('backup transfer passed identity, authentication, replay and interruption checks')


if __name__ == '__main__':
    run()
