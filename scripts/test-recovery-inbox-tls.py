#!/usr/bin/env python3
"""Exercise complete-set mTLS storage, interruption, replay and isolation."""
import importlib.util
import json
import os
from pathlib import Path
import selectors
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
from unittest.mock import patch

import t4panel_recovery_inbox as full
import t4panel_recovery_inbox_tls as transport
from t4panel_recovery_pair import make as make_pair
from t4panel_recovery_pair_tls import write_file
from t4panel_update_snapshot import _copy
from t4panel_update_store import UpdateStore


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PAIR = load('full_pair_fixture', 'test-recovery-pair.py')
TLS = PAIR.BACKUP.TLS
BOT, PEER = PAIR.BOT, PAIR.PEER
SOURCE, TARGET, EPOCH, OPERATION, KEY = PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY


def fixture(root, suffix='one'):
    root.mkdir(mode=0o700)
    backup, snapshot = PAIR.BACKUP.fixture(root, suffix), PAIR.snapshot(root)
    result = root / 'set'
    result.mkdir(mode=0o700)
    recovery, inbox = result / 'recovery', result / 'inbox'
    recovery.mkdir(mode=0o700)
    inbox.mkdir(mode=0o700)
    shutil.copytree(backup, recovery / 'backup')
    write_file(recovery / 'journal.json', snapshot)
    write_file(recovery / 'pair.json', make_pair(backup, snapshot, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    inbox_root = root / 'source-inbox'
    inbox_root.mkdir(mode=0o700)
    UpdateStore.provision(BOT, inbox_root)
    store = UpdateStore(BOT, inbox_root)
    try:
        assert store.enqueue({'update_id': 42, 'message': {'text': 'synthetic ' + suffix}})
        _copy(store, inbox)
    finally:
        store.close()
    write_file(result / 'set.json', full.receipt(result, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    assert full.verify_set(result, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY)['inboxTotal'] == 1
    return result


def exchange(server, client, pins, destination, source_set, *, source_key=KEY, target_key=KEY,
             client_pin=None, server_pin=None, source_epoch=EPOCH, target_epoch=EPOCH, target_bot=BOT,
             fault=lambda _stage: None):
    return TLS.exchange(server, client,
        lambda secure: transport.send_set(secure, source_set, BOT, SOURCE, TARGET, source_epoch, OPERATION,
                                          source_key, client_pin or pins[0], timeout=10),
        lambda secure: transport.receive_set(secure, destination, target_bot, SOURCE, TARGET, target_epoch, OPERATION,
                                             target_key, server_pin or pins[1], timeout=10, fault=fault))


def stored(result, *, reused=False):
    sent, received = result
    if isinstance(sent, Exception) or isinstance(received, Exception):
        raise AssertionError(f'full recovery transfer failed: {sent!r}; {received!r}')
    assert sent['stored'] and received['stored'] and sent['reused'] == received['reused'] == reused
    assert not sent['safeToActivate'] and not received['safeToActivate']
    return Path(received['path'])


def reject_inputs(server, client, pins, root, source_set):
    for options in ({'client_pin': '0' * 64}, {'server_pin': '0' * 64}, {'source_key': b'x' * 32},
                    {'target_key': b'x' * 32}, {'source_epoch': EPOCH + 1}, {'target_epoch': EPOCH + 1},
                    {'target_bot': PEER}):
        sent, received = exchange(server, client, pins, root, source_set, **options)
        assert isinstance(sent, Exception) and isinstance(received, Exception), options


def interrupted(server, client, pins, destination, source_set):
    def sender(secure):
        receipt = transport.read_receipt(source_set)
        secure.sendall(struct.pack('!I', len(receipt)) + receipt)
        assert secure.recv(1) == b'\x01'
        secure.sendall(struct.pack('!Q', 300) + b'partial')
    sent, received = TLS.exchange(server, client, sender,
        lambda secure: transport.receive_set(secure, destination, BOT, SOURCE, TARGET, EPOCH, OPERATION,
                                              KEY, pins[1], timeout=10))
    assert not isinstance(sent, Exception) and isinstance(received, Exception)
    assert not (destination / f'recovery-inbox-{BOT}-{OPERATION}').exists()
    assert not any(path.name.startswith(f'.incoming-recovery-inbox-{BOT}-{OPERATION}-') for path in destination.iterdir())
    stored(exchange(server, client, pins, destination, source_set))


def tampered_transfer(server, client, pins, destination, source_set):
    original = transport.send_file
    def corrupt(sock, path, owner, limit, until):
        if path.name.endswith('.sqlite3'):
            data = path.read_bytes()
            altered = data[:-1] + bytes([data[-1] ^ 1])
            transport.send(sock, struct.pack('!Q', len(altered)) + altered, until)
        else:
            original(sock, path, owner, limit, until)
    with patch.object(transport, 'send_file', side_effect=corrupt):
        sent, received = exchange(server, client, pins, destination, source_set)
    assert isinstance(sent, Exception) and isinstance(received, Exception)
    assert not (destination / f'recovery-inbox-{BOT}-{OPERATION}').exists()


def lost_receipt(server, client, pins, destination, source_set):
    def fail(stage):
        if stage == 'after_publish':
            raise OSError('synthetic lost receipt')
    sent, received = exchange(server, client, pins, destination, source_set, fault=fail)
    assert isinstance(sent, Exception) and isinstance(received, OSError)
    final = stored(exchange(server, client, pins, destination, source_set), reused=True)
    assert full.verify_set(final, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY)['inboxTotal'] == 1


def stale_stage(server, client, pins, destination, source_set):
    stage = destination / f'.incoming-recovery-inbox-{BOT}-{OPERATION}-{("a" * 32)}'
    peer_stage = destination / f'.incoming-recovery-inbox-{PEER}-{OPERATION}-{("b" * 32)}'
    for path in (stage, stage / 'tree', stage / 'tree' / 'recovery', stage / 'tree' / 'recovery' / 'backup'):
        path.mkdir(mode=0o700)
    (stage / 'tree' / 'recovery' / 'backup' / 'backup.tar.gz').write_bytes(b'partial')
    (stage / 'tree' / 'recovery' / 'backup' / 'backup.tar.gz').chmod(0o600)
    peer_stage.mkdir(mode=0o700)
    stored(exchange(server, client, pins, destination, source_set))
    assert not stage.exists() and peer_stage.exists()


def crash_at(server, client, pins, root, source_set, boundary):
    destination = root / ('crash-' + boundary)
    destination.mkdir(mode=0o700)
    peer_stage = destination / f'.incoming-recovery-inbox-{PEER}-{OPERATION}-{("d" * 32)}'
    peer_stage.mkdir(mode=0o700)
    certs = root / 'certs'
    helper = Path(__file__).with_name('test-recovery-inbox-crash.py')
    args = [sys.executable, str(helper), str(destination), str(certs / 'ca.pem'), str(certs / 'server.pem'),
            str(certs / 'server.key'), pins[1], boundary]
    process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    selector = selectors.DefaultSelector()
    try:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(15):
            raise RuntimeError('crash fixture did not report readiness')
        port = json.loads(process.stdout.readline())['port']
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=10) as connection:
                with client.wrap_socket(connection, server_hostname='zone.test') as secure:
                    transport.send_set(secure, source_set, BOT, SOURCE, TARGET, EPOCH, OPERATION,
                                       KEY, pins[0], timeout=10)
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
    final = destination / f'recovery-inbox-{BOT}-{OPERATION}'
    assert final.exists() == (boundary == 'after_publish')
    assert any(path.name.startswith(f'.incoming-recovery-inbox-{BOT}-{OPERATION}-') for path in destination.iterdir())
    stored(exchange(server, client, pins, destination, source_set), reused=boundary == 'after_publish')
    assert peer_stage.is_dir()
    assert not any(path.name.startswith(f'.incoming-recovery-inbox-{BOT}-{OPERATION}-') for path in destination.iterdir())


def run():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-recovery-inbox-tls-') as name:
        root = Path(name)
        source_set, other = fixture(root / 'source'), fixture(root / 'other', 'two')
        names = ('certs', 'destination', 'partial', 'lost', 'tampered', 'stale', 'unsafe')
        for item in names:
            (root / item).mkdir(mode=0o700)
        server, client, pins = TLS.certificates(root / 'certs')
        for path in (root / 'certs').iterdir():
            path.chmod(0o600)
        final = stored(exchange(server, client, pins, root / 'destination', source_set))
        assert stored(exchange(server, client, pins, root / 'destination', source_set), reused=True) == final
        sent, received = exchange(server, client, pins, root / 'destination', other)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        reject_inputs(server, client, pins, root / 'partial', source_set)
        interrupted(server, client, pins, root / 'partial', source_set)
        lost_receipt(server, client, pins, root / 'lost', source_set)
        tampered_transfer(server, client, pins, root / 'tampered', source_set)
        stale_stage(server, client, pins, root / 'stale', source_set)
        unsafe = root / 'unsafe' / f'.incoming-recovery-inbox-{BOT}-{OPERATION}-{("c" * 32)}'
        unsafe.symlink_to('/tmp')
        sent, received = exchange(server, client, pins, root / 'unsafe', source_set)
        assert isinstance(sent, Exception) and isinstance(received, Exception) and unsafe.is_symlink()
        for boundary in ('stage_prepared', 'first_component', 'before_publish', 'after_publish'):
            crash_at(server, client, pins, root, source_set, boundary)
    print('recovery and inbox mTLS transfer passed interruption, replay, tampering and peer checks')


if __name__ == '__main__':
    run()
