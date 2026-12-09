#!/usr/bin/env python3
"""Exercise coordinated closed recovery transport on an isolated runner."""
import importlib.util
import os
from pathlib import Path
import shutil
import tempfile

import t4panel_recovery_closed_tls as transport
from t4panel_recovery_closed_verify import receipt, verify
from t4panel_telegram_state_snapshot import capture
from t4panel_update_snapshot import _write


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


INBOX = load('closed_tls_inbox_fixture', 'test-recovery-inbox-tls.py')
BOT, PEER = INBOX.BOT, INBOX.PEER
SOURCE, TARGET, EPOCH, OPERATION, KEY = INBOX.SOURCE, INBOX.TARGET, INBOX.EPOCH, INBOX.OPERATION, INBOX.KEY
TOKEN = BOT + ':' + 'A' * 24


def fixture(root, suffix='one'):
    root.mkdir(mode=0o700)
    source = INBOX.fixture(root / 'bot-data', suffix)
    closed = root / 'closed'
    closed.mkdir(mode=0o700)
    shutil.copytree(source, closed / 'source')
    telegram, state = closed / 'telegram', root / 'state'
    telegram.mkdir(mode=0o700)
    state.mkdir(mode=0o700)
    tree = state / TOKEN
    tree.mkdir(mode=0o700)
    (tree / 'td.binlog').write_bytes(b'synthetic closed state')
    (tree / 'td.binlog').chmod(0o600)
    result = capture(BOT, TOKEN, OPERATION, KEY, state, telegram,
                     service_uid=os.geteuid(), service_gid=os.getegid())
    _write(closed / 'closed.json', receipt(closed, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, result['tag']))
    assert verify(closed, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, TOKEN)['verified']
    return closed


def exchange(server, client, pins, destination, source_set, *, sender_key=KEY, receiver_key=KEY,
             sender_token=TOKEN, receiver_token=TOKEN, receiver_epoch=EPOCH, client_pin=None,
             server_pin=None, fault=lambda _stage: None):
    return INBOX.TLS.exchange(server, client,
        lambda secure: transport.send_closed(secure, source_set, BOT, SOURCE, TARGET, EPOCH, OPERATION,
            sender_key, sender_token, client_pin or pins[0], timeout=10),
        lambda secure: transport.receive_closed(secure, destination, BOT, SOURCE, TARGET, receiver_epoch, OPERATION,
            receiver_key, receiver_token, server_pin or pins[1], timeout=10, fault=fault))


def stored(result, reused=False):
    sent, received = result
    if isinstance(sent, Exception) or isinstance(received, Exception):
        raise AssertionError(f'closed recovery transfer failed: {sent!r}; {received!r}')
    assert sent['stored'] and received['stored'] and sent['reused'] == received['reused'] == reused
    assert not sent['safeToActivate'] and not received['safeToActivate']
    return Path(received['path'])


def interruptions(server, client, pins, root, source_set):
    for boundary in ('stage_prepared', 'first_component', 'before_publish', 'after_publish'):
        destination = root / ('interrupted-' + boundary)
        destination.mkdir(mode=0o700)
        def stop(point):
            if point == boundary:
                raise OSError('synthetic interruption')
        sent, received = exchange(server, client, pins, destination, source_set, fault=stop)
        assert isinstance(sent, Exception) and isinstance(received, OSError)
        final = destination / f'closed-recovery-{BOT}-{OPERATION}'
        assert final.exists() == (boundary == 'after_publish')
        assert not any(path.name.startswith('.incoming-closed-') for path in destination.iterdir())
        stored(exchange(server, client, pins, destination, source_set), reused=boundary == 'after_publish')


def exercise(root):
    source, other = fixture(root / 'first'), fixture(root / 'other', 'two')
    certs, destination, rejected = (root / part for part in ('certs', 'destination', 'rejected'))
    for path in (certs, destination, rejected):
        path.mkdir(mode=0o700)
    server, client, pins = INBOX.TLS.certificates(certs)
    final = stored(exchange(server, client, pins, destination, source))
    assert verify(final, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, TOKEN)['verified']
    stored(exchange(server, client, pins, destination, source), reused=True)
    for options in ({'client_pin': '0' * 64}, {'server_pin': '0' * 64}, {'sender_key': b'x' * 32},
                    {'receiver_key': b'x' * 32}, {'receiver_epoch': EPOCH + 1},
                    {'receiver_token': BOT + ':' + 'B' * 24}):
        sent, received = exchange(server, client, pins, rejected, source, **options)
        assert isinstance(sent, Exception) and isinstance(received, Exception), options
    sent, received = exchange(server, client, pins, destination, other)
    assert isinstance(sent, Exception) and isinstance(received, ValueError)
    interruptions(server, client, pins, root, source)
    stage = rejected / (f'.incoming-closed-{BOT}-{OPERATION}-' + 'a' * 32)
    stage.mkdir(mode=0o700)
    (stage / 'unknown').write_bytes(b'')
    sent, received = exchange(server, client, pins, rejected, source)
    assert isinstance(sent, Exception) and isinstance(received, ValueError) and (stage / 'unknown').exists()


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-closed-tls-') as name:
        exercise(Path(name))
    print('closed recovery transport preserved authentication, retries and interruption boundaries')


if __name__ == '__main__':
    main()
