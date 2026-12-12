#!/usr/bin/env python3
"""Exercise coordinated closed recovery transport on an isolated runner."""
import importlib.util
import json
import os
from pathlib import Path
import selectors
import shutil
import socket
import subprocess
import sys
import tempfile

import t4panel_recovery_closed_tls as transport
from t4panel_recovery_closed_verify import receipt, verify
from t4panel_telegram_state_snapshot import capture
from t4panel_update_snapshot import _write
import t4panel_session_transfer_format as sessions


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


INBOX = load('closed_tls_inbox_fixture', 'test-recovery-inbox-tls.py')
BOT, PEER = INBOX.BOT, INBOX.PEER
SOURCE, TARGET, EPOCH, OPERATION, KEY = INBOX.SOURCE, INBOX.TARGET, INBOX.EPOCH, INBOX.OPERATION, INBOX.KEY
TOKEN = BOT + ':' + 'A' * 24


def fixture(root, suffix='one', *, session=False):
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
    if session:
        _write(closed / 'session.json', sessions.encoded(
            sessions.build(BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, 800, 1000)))
    _write(closed / 'closed.json', receipt(closed, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, result['tag']))
    assert verify(closed, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, TOKEN)['verified']
    return closed


def exchange(server, client, pins, destination, source_set, *, sender_key=KEY, receiver_key=KEY,
             sender_token=TOKEN, receiver_token=TOKEN, receiver_epoch=EPOCH, receiver_bot=BOT,
             receiver_source=SOURCE, client_pin=None,
             server_pin=None, fault=lambda _stage: None):
    return INBOX.TLS.exchange(server, client,
        lambda secure: transport.send_closed(secure, source_set, BOT, SOURCE, TARGET, EPOCH, OPERATION,
            sender_key, sender_token, client_pin or pins[0], timeout=10),
        lambda secure: transport.receive_closed(secure, destination, receiver_bot, receiver_source, TARGET, receiver_epoch, OPERATION,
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


def crash_at(server, client, pins, root, source_set, boundary):
    destination = root / ('crash-' + boundary)
    destination.mkdir(mode=0o700)
    peer_stage = destination / (f'.incoming-closed-{PEER}-{OPERATION}-' + 'd' * 32)
    peer_stage.mkdir(mode=0o700)
    certs = root / 'certs'
    helper = Path(__file__).with_name('test-recovery-closed-crash.py')
    args = [sys.executable, str(helper), str(destination), str(certs / 'ca.pem'), str(certs / 'server.pem'),
            str(certs / 'server.key'), pins[1], boundary]
    process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    selector = selectors.DefaultSelector()
    try:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(15):
            raise RuntimeError('closed recovery crash fixture did not report readiness')
        port = json.loads(process.stdout.readline())['port']
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=10) as connection:
                with client.wrap_socket(connection, server_hostname='zone.test') as secure:
                    transport.send_closed(secure, source_set, BOT, SOURCE, TARGET, EPOCH, OPERATION,
                                          KEY, TOKEN, pins[0], timeout=10)
        except (OSError, EOFError, RuntimeError):
            pass
        else:
            raise AssertionError('crashed receiver acknowledged the transfer')
        assert process.wait(timeout=15) == 73
    finally:
        selector.close()
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=10)
    final = destination / f'closed-recovery-{BOT}-{OPERATION}'
    assert final.exists() == (boundary == 'after_publish')
    assert any(path.name.startswith(f'.incoming-closed-{BOT}-{OPERATION}-') for path in destination.iterdir())
    stored(exchange(server, client, pins, destination, source_set), reused=boundary == 'after_publish')
    assert peer_stage.is_dir()
    assert not any(path.name.startswith(f'.incoming-closed-{BOT}-{OPERATION}-') for path in destination.iterdir())


def exercise(root):
    source, other = fixture(root / 'first'), fixture(root / 'other', 'two')
    session_source = fixture(root / 'with-session', session=True)
    certs, destination, rejected = (root / part for part in ('certs', 'destination', 'rejected'))
    for path in (certs, destination, rejected):
        path.mkdir(mode=0o700)
    server, client, pins = INBOX.TLS.certificates(certs)
    for path in certs.iterdir():
        path.chmod(0o600)
    final = stored(exchange(server, client, pins, destination, source))
    legacy = verify(final, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, TOKEN)
    assert legacy['verified'] and not legacy['sessionStateIncluded']
    session_destination = root / 'session-destination'
    session_destination.mkdir(mode=0o700)
    session_final = stored(exchange(server, client, pins, session_destination, session_source))
    session_report = verify(session_final, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, TOKEN)
    assert session_report['verified'] and session_report['sessionStateIncluded']
    session_file = session_final / 'session.json'
    snapshot = session_file.read_bytes()
    session_file.write_bytes(snapshot + b' ')
    try:
        sent, received = exchange(server, client, pins, session_destination, session_source)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
    finally:
        session_file.write_bytes(snapshot)
    stored(exchange(server, client, pins, session_destination, session_source), reused=True)
    stored(exchange(server, client, pins, destination, source), reused=True)
    archive = final / 'telegram' / f'telegram-state-{BOT}-{OPERATION}.tar.gz'
    original = archive.read_bytes()
    archive.write_bytes(original + b'altered')
    try:
        sent, received = exchange(server, client, pins, destination, source)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
    finally:
        archive.write_bytes(original)
    stored(exchange(server, client, pins, destination, source), reused=True)
    for options in ({'client_pin': '0' * 64}, {'server_pin': '0' * 64}, {'sender_key': b'x' * 32},
                    {'receiver_key': b'x' * 32}, {'receiver_epoch': EPOCH + 1},
                    {'receiver_source': 'other'}, {'receiver_bot': PEER, 'receiver_token': PEER + ':' + 'A' * 24},
                    {'receiver_token': BOT + ':' + 'B' * 24}):
        sent, received = exchange(server, client, pins, rejected, source, **options)
        assert isinstance(sent, Exception) and isinstance(received, Exception), options
    sent, received = exchange(server, client, pins, destination, other)
    assert isinstance(sent, Exception) and isinstance(received, ValueError)
    interruptions(server, client, pins, root, source)
    for boundary in ('stage_prepared', 'first_component', 'before_publish', 'after_publish'):
        crash_at(server, client, pins, root, source, boundary)
    held = transport._lock(rejected, BOT)
    try:
        peer = transport._lock(rejected, PEER)
        os.close(peer)
        sent, received = exchange(server, client, pins, rejected, source)
        assert isinstance(sent, Exception) and isinstance(received, Exception)
    finally:
        os.close(held)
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
