#!/usr/bin/env python3
"""Exercise the snapshot transport over mutually authenticated disposable TLS."""
import importlib.util
import json
import os
from pathlib import Path
import struct
import tempfile
from unittest.mock import patch

from t4panel_update_intake import set_paused
from t4panel_update_snapshot import export
from t4panel_update_snapshot_auth import signature
from t4panel_update_store import UpdateStore
from t4panel_update_tls import MAX_DATABASE, receive_snapshot, send_snapshot
from t4panel_update_tls import _send as transport_send

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)
TLS_SPEC = importlib.util.spec_from_file_location('tls_fixture', Path(__file__).with_name('test-tls-fixture.py'))
TLS = importlib.util.module_from_spec(TLS_SPEC)
TLS_SPEC.loader.exec_module(TLS)
certificates = TLS.certificates


def exchange(server, client, pins, destination, expected_bot, sender, *, client_pin=None, server_pin=None):
    return TLS.exchange(server, client, lambda secure: sender(secure, client_pin or pins[0]),
                        lambda secure: receive_snapshot(secure, destination, expected_bot, b'k' * 32,
                            server_pin or pins[1], owner=os.geteuid(), timeout=10))


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-update-tls-') as name:
        root = Path(name)
        certs, zone = root / 'certs', root / 'zone'
        certs.mkdir(mode=0o700)
        zone.mkdir(mode=0o700)
        manager, _routes, _runtime, _locks = FIXTURE.fixture(zone)
        inbox, snapshots, destination = (root / part for part in ('inbox', 'snapshots', 'destination'))
        for directory in (inbox, snapshots, destination):
            directory.mkdir(mode=0o700)
        UpdateStore.provision(BOT, inbox, owner=os.geteuid())
        store = UpdateStore(BOT, inbox, owner=os.geteuid())
        try:
            store.enqueue({'update_id': 42, 'message': {'text': 'synthetic'}})
            manager.stop(BOT, timeout=0)
            set_paused(BOT, inbox, True, owner=os.geteuid())
            snapshot = Path(export(store, manager, snapshots)['path'])
        finally:
            store.close()
        server, client, pins = certificates(certs)
        transfer, key = 'a' * 32, b'k' * 32
        tag = signature(BOT, snapshot, transfer, key, owner=os.geteuid())
        def send(secure, pin):
            return send_snapshot(secure, snapshot, BOT, transfer, key, tag, pin, owner=os.geteuid(), timeout=10)
        for _ in range(2):
            sent, received = exchange(server, client, pins, destination, BOT, send)
            assert not isinstance(sent, Exception), f'{sent!r}; receiver: {received!r}'
            assert not isinstance(received, Exception), repr(received)
            assert sent['stored'] and received['stored'] and Path(received['path']).is_dir()
        store = UpdateStore(BOT, inbox, owner=os.geteuid())
        try:
            store.enqueue({'update_id': 43})
            changed = Path(export(store, manager, snapshots)['path'])
        finally:
            store.close()
        changed_tag = signature(BOT, changed, transfer, key, owner=os.geteuid())
        def replay_conflict(secure, pin):
            return send_snapshot(secure, changed, BOT, transfer, key, changed_tag, pin,
                                 owner=os.geteuid(), timeout=10)
        sent, received = exchange(server, client, pins, destination, BOT, replay_conflict)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        sent, received = exchange(server, client, pins, destination, BOT, send, client_pin='0' * 64)
        assert isinstance(sent, ValueError) and isinstance(received, Exception)
        sent, received = exchange(server, client, pins, destination, BOT, send, server_pin='0' * 64)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        sent, received = exchange(server, client, pins, destination, PEER, send)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        wrong_key = b'z' * 32
        wrong_tag = signature(BOT, snapshot, transfer, wrong_key, owner=os.geteuid())
        def unauthenticated(secure, pin):
            return send_snapshot(secure, snapshot, BOT, transfer, wrong_key, wrong_tag, pin,
                                 owner=os.geteuid(), timeout=10)
        sent, received = exchange(server, client, pins, destination, BOT, unauthenticated)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        interrupted_id = 'c' * 32
        interrupted_tag = signature(BOT, snapshot, interrupted_id, key, owner=os.geteuid())
        def interrupted(secure, _pin):
            header = json.dumps({'botId': BOT, 'transferId': interrupted_id, 'tag': interrupted_tag}).encode()
            secure.sendall(struct.pack('!I', len(header)) + header + struct.pack('!Q', 300) + b'partial')
        _sent, received = exchange(server, client, pins, destination, BOT, interrupted)
        assert isinstance(received, Exception)
        assert not (destination / f'updates-{BOT}-{interrupted_id}').exists()
        def retry(secure, pin):
            return send_snapshot(secure, snapshot, BOT, interrupted_id, key, interrupted_tag, pin,
                                 owner=os.geteuid(), timeout=10)
        sent, received = exchange(server, client, pins, destination, BOT, retry)
        assert sent['stored'] and received['stored']
        lost_id = 'd' * 32
        lost_tag = signature(BOT, snapshot, lost_id, key, owner=os.geteuid())
        def lost_receipt(secure, pin):
            return send_snapshot(secure, snapshot, BOT, lost_id, key, lost_tag, pin,
                                 owner=os.geteuid(), timeout=10)
        def interrupted_ack(secure, data, deadline):
            if data == b'\x01':
                raise OSError('simulated lost storage receipt')
            return transport_send(secure, data, deadline)
        with patch('t4panel_update_tls._send', side_effect=interrupted_ack):
            sent, received = exchange(server, client, pins, destination, BOT, lost_receipt)
        assert isinstance(sent, Exception) and isinstance(received, OSError)
        assert (destination / f'updates-{BOT}-{lost_id}').is_dir()
        sent, received = exchange(server, client, pins, destination, BOT, lost_receipt)
        assert sent['stored'] and received['stored']
        def oversized(secure, _pin):
            header = json.dumps({'botId': BOT, 'transferId': 'b' * 32, 'tag': tag}).encode()
            secure.sendall(struct.pack('!I', len(header)) + header + struct.pack('!Q', 0)
                           + struct.pack('!Q', MAX_DATABASE + 1))
            return secure.recv(1)
        _sent, received = exchange(server, client, pins, destination, BOT, oversized)
        assert isinstance(received, ValueError)
        assert not any(path.name.startswith('.incoming-') for path in destination.iterdir())
    print('mutual TLS snapshot transfer, duplicate storage, peer pin and bounds passed')


if __name__ == '__main__':
    run()
