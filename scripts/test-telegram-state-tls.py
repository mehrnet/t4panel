#!/usr/bin/env python3
"""Exercise offline Bot API state transfer over mutually authenticated TLS."""
import importlib.util
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from t4panel_telegram_state_snapshot import capture, restore_staged
import t4panel_telegram_state_tls as transport

BOT = '8863203143'
TOKEN = BOT + ':' + 'A' * 24
KEY = b'k' * 32
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-tls-fixture.py'))
TLS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(TLS)


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-telegram-tls-') as name:
        root = Path(name)
        source, archives, incoming, restored, certs = (root / part for part in
            ('source', 'archives', 'incoming', 'restored', 'certs'))
        for directory in (source, archives, incoming, restored, certs):
            directory.mkdir(mode=0o700)
        tree = source / TOKEN
        tree.mkdir(mode=0o750)
        (tree / 'td.binlog').write_bytes(b'synthetic protected state')
        (tree / 'td.binlog').chmod(0o600)
        options = {'service_uid': os.geteuid(), 'service_gid': os.getegid(), 'owner': os.geteuid()}
        operation = 'a' * 32
        result = capture(BOT, TOKEN, operation, KEY, source, archives, **options)
        archive = archives / f'telegram-state-{BOT}-{operation}.tar.gz'
        server, client, pins = TLS.certificates(certs)
        def exchange(archive_path, item, *, expected_token=TOKEN, server_pin=None, client_pin=None):
            sender = lambda secure: transport.send_state(secure, archive_path, BOT, TOKEN, item['operationId'],
                KEY, item['tag'], client_pin or pins[0], owner=os.geteuid(), timeout=10)
            receiver = lambda secure: transport.receive_state(secure, incoming, BOT, expected_token,
                item['operationId'], KEY, server_pin or pins[1], owner=os.geteuid(), timeout=10)
            return TLS.exchange(server, client, sender, receiver)
        wire, original_send = [], transport.send
        def record(secure, data, until):
            wire.append(bytes(data))
            return original_send(secure, data, until)
        with patch.object(transport, 'send', side_effect=record):
            sent, received = exchange(archive, result)
        assert not isinstance(sent, Exception), f'{sent!r}; receiver: {received!r}'
        assert sent['stored'] and received['stored'] and TOKEN.encode() not in b''.join(wire)
        received_archive = incoming / archive.name
        destination = restored / f'telegram-state-{BOT}-{operation}'
        assert restore_staged(BOT, TOKEN, operation, KEY, result['tag'], received_archive, destination,
                              owner=os.geteuid())['staged']
        assert (destination / 'tree' / 'td.binlog').read_bytes() == b'synthetic protected state'
        sent, received = exchange(archive, result)
        assert sent['stored'] and received['stored']
        sent, received = exchange(archive, result, client_pin='0' * 64)
        assert isinstance(sent, ValueError) and isinstance(received, Exception)
        sent, received = exchange(archive, result, server_pin='0' * 64)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        sent, received = exchange(archive, result, expected_token=BOT + ':' + 'B' * 24)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        (tree / 'td.binlog').write_bytes(b'changed source')
        alternate_root = root / 'alternate'
        alternate_root.mkdir(mode=0o700)
        alternate = capture(BOT, TOKEN, operation, KEY, source, alternate_root, **options)
        sent, received = exchange(alternate_root / archive.name, alternate)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        assert not any(path.name.startswith('.telegram-incoming-') for path in incoming.iterdir())
    print('encrypted Telegram state transfer, token binding and replay rejection passed')


if __name__ == '__main__':
    run()
