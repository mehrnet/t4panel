#!/usr/bin/env python3
"""Exercise private legacy evidence transfer over disposable mutual TLS."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
from unittest.mock import patch

from t4panel_legacy_journal_evidence import _tag
from t4panel_legacy_transfer_files import verify_tree
from t4panel_legacy_transfer_tls import MAX_HEADER, receive_bundle, send_bundle
from t4panel_legacy_transfer_tls import send as transport_send


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


FIXTURE = module('legacy_journal_fixture', 'test-legacy-journal-evidence.py')
TLS = module('tls_fixture', 'test-tls-fixture.py')
SOURCE = FIXTURE.CAPTURE


def transfer(server, client, pins, destination, inbox, evidence, *, key=SOURCE.KEY,
             client_pin=None, server_pin=None, receiver_key=SOURCE.KEY, expected_bot=SOURCE.BOT):
    return TLS.exchange(server, client,
        lambda secure: send_bundle(secure, inbox, evidence, SOURCE.BOT, SOURCE.OPERATION, SOURCE.EPOCH,
                                   SOURCE.GENERATION, key, client_pin or pins[0], timeout=10),
        lambda secure: receive_bundle(secure, destination, expected_bot, SOURCE.OPERATION, SOURCE.EPOCH,
                                      SOURCE.GENERATION, receiver_key, server_pin or pins[1], timeout=10))


def assert_stored(sent, received):
    if isinstance(sent, Exception) or isinstance(received, Exception):
        raise AssertionError(f'legacy bundle transfer failed: {sent!r}; {received!r}')
    assert sent['stored'] and received['stored'] and not sent['safeToActivate'] and not received['safeToActivate']


def reject_manifest(server, client, destination, pins, document, trailer=b''):
    header = json.dumps(document, separators=(',', ':')).encode()
    def malformed(secure):
        secure.sendall(struct.pack('!I', len(header)) + header + trailer)
    sent, received = TLS.exchange(server, client, malformed,
        lambda secure: receive_bundle(secure, destination, SOURCE.BOT, SOURCE.OPERATION, SOURCE.EPOCH,
                                      SOURCE.GENERATION, SOURCE.KEY, pins[1], timeout=10))
    assert isinstance(received, Exception), repr(sent)
    assert not any(path.name.startswith('.incoming-legacy-') for path in destination.iterdir())


def run():
    if os.geteuid() != 0:
        raise RuntimeError('legacy transfer test requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-legacy-transfer-') as name:
        root = Path(name)
        inbox, _receipt = SOURCE.fixture(root)
        evidence, data, _signed = FIXTURE.evidence_fixture(root, inbox)
        certs, destination, lost = (root / part for part in ('certs', 'destination', 'lost'))
        for directory in (certs, destination, lost):
            directory.mkdir(mode=0o700)
        server, client, pins = TLS.certificates(certs)
        sent, received = transfer(server, client, pins, destination, inbox, evidence)
        assert_stored(sent, received)
        final = Path(received['path'])
        signed, journal, document = verify_tree(final, SOURCE.BOT, SOURCE.OPERATION, SOURCE.EPOCH,
                                                SOURCE.GENERATION, SOURCE.KEY)
        assert signed['sourceComplete'] is False and journal['executionDrained'] == 'unknown'
        assert document['pending'] == ['42.json'] and document['done'] == ['41']
        assert (final / inbox.name / 'snapshot' / 'pending' / '42.json').read_bytes() == (
            inbox / 'snapshot' / 'pending' / '42.json').read_bytes()
        sent, received = transfer(server, client, pins, destination, inbox, evidence)
        assert_stored(sent, received)
        assert Path(received['path']) == final
        for kwargs in ({'client_pin': '0' * 64}, {'server_pin': '0' * 64},
                       {'key': b'x' * 32}, {'receiver_key': b'x' * 32}, {'expected_bot': '8973044179'}):
            sent, received = transfer(server, client, pins, destination, inbox, evidence, **kwargs)
            assert isinstance(sent, Exception) and isinstance(received, Exception)
        changed_root = root / 'changed'
        changed_root.mkdir(mode=0o700)
        changed = changed_root / evidence.name
        shutil.copytree(evidence, changed)
        conflict = copy.deepcopy(data)
        conflict['records'][0]['status'] = 'executing'
        conflict['evidenceTag'] = _tag(conflict, SOURCE.KEY)
        FIXTURE.write(changed / 'evidence.json', json.dumps(conflict).encode())
        sent, received = transfer(server, client, pins, destination, inbox, changed)
        assert isinstance(sent, Exception) and isinstance(received, ValueError)
        assert verify_tree(final, SOURCE.BOT, SOURCE.OPERATION, SOURCE.EPOCH, SOURCE.GENERATION, SOURCE.KEY)[1] == journal
        document['pending'] = ['../escape']
        reject_manifest(server, client, lost, pins, document)
        document['pending'] = ['42.json']
        reject_manifest(server, client, lost, pins, document, struct.pack('!Q', 300) + b'partial')
        sent, received = TLS.exchange(server, client,
            lambda secure: secure.sendall(struct.pack('!I', MAX_HEADER + 1)),
            lambda secure: receive_bundle(secure, lost, SOURCE.BOT, SOURCE.OPERATION, SOURCE.EPOCH,
                                          SOURCE.GENERATION, SOURCE.KEY, pins[1], timeout=10))
        assert isinstance(received, ValueError), repr(sent)
        def drop_receipt(sock, data, until):
            if data == b'\x01':
                raise OSError('synthetic lost receipt')
            return transport_send(sock, data, until)
        with patch('t4panel_legacy_transfer_tls.send', side_effect=drop_receipt):
            sent, received = transfer(server, client, pins, lost, inbox, evidence)
        assert isinstance(sent, Exception) and isinstance(received, OSError)
        assert (lost / f'legacy-bundle-{SOURCE.BOT}-{SOURCE.OPERATION}').is_dir()
        sent, received = transfer(server, client, pins, lost, inbox, evidence)
        assert_stored(sent, received)
        assert not any(path.name.startswith('.incoming-legacy-') for path in lost.iterdir())
    print('legacy evidence and inbox transfer passed TLS, replay, identity and interruption checks')


if __name__ == '__main__':
    run()
