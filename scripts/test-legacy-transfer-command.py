#!/usr/bin/env python3
"""Exercise the actual one-shot transfer commands on disposable loopback sockets."""
import importlib.util
import json
import os
from pathlib import Path
import selectors
import socket
import subprocess
import sys
import tempfile


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


FIXTURE = module('legacy_transfer_fixture', 'test-legacy-transfer-tls.py')
SOURCE = FIXTURE.SOURCE
COMMAND = Path(__file__).with_name('t4panel_legacy_transfer_command.py')


def common(root, certs, role, pin):
    return ['--bot-id', SOURCE.BOT, '--operation', SOURCE.OPERATION, '--epoch', str(SOURCE.EPOCH),
            '--source-generation', SOURCE.GENERATION, '--source', FIXTURE.SOURCE_ZONE,
            '--target', FIXTURE.TARGET_ZONE, '--key-file', str(root / 'capture.key'),
            '--ca', str(certs / 'ca.pem'), '--certificate', str(certs / (role + '.pem')),
            '--private-key', str(certs / (role + '.key')), '--peer-sha256', pin,
            '--address', '127.0.0.1', '--timeout', '5']


def receiver(root, certs, pins, destination):
    args = [sys.executable, str(COMMAND), 'receive', *common(root, certs, 'server', pins[1]),
            '--port', '0', '--destination-dir', str(destination)]
    process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    selector = selectors.DefaultSelector()
    try:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(15):
            raise RuntimeError('receiver did not report readiness')
        ready = json.loads(process.stdout.readline())
        assert ready['listening'] is True and ready['safeToActivate'] is False
        return process, ready['port']
    except BaseException:
        process.kill()
        process.communicate(timeout=10)
        raise
    finally:
        selector.close()


def sender(root, certs, pins, port, inbox, evidence, *, pin=None, server_name='zone.test'):
    args = [sys.executable, str(COMMAND), 'send', *common(root, certs, 'client', pin or pins[0]),
            '--port', str(port), '--server-name', server_name, '--inbox-capture-dir', str(inbox),
            '--evidence-dir', str(evidence)]
    return subprocess.run(args, text=True, capture_output=True, timeout=20)


def exchange(root, certs, pins, destination, inbox, evidence, **kwargs):
    process, port = receiver(root, certs, pins, destination)
    try:
        sent = sender(root, certs, pins, port, inbox, evidence, **kwargs)
        output, error = process.communicate(timeout=20)
        return sent, process.returncode, output, error
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)


def run():
    if os.geteuid() != 0:
        raise RuntimeError('legacy transfer command test requires isolated root CI')
    with tempfile.TemporaryDirectory(prefix='t4panel-transfer-command-') as name:
        root = Path(name)
        inbox, _receipt = SOURCE.fixture(root)
        evidence, _data, _signed = FIXTURE.FIXTURE.evidence_fixture(root, inbox)
        certs, target = root / 'certs', root / 'target'
        certs.mkdir(mode=0o700)
        target.mkdir(mode=0o700)
        _server, _client, pins = FIXTURE.TLS.certificates(certs)
        for path in certs.iterdir():
            path.chmod(0o600)
        (root / 'capture.key').write_bytes(SOURCE.KEY)
        (root / 'capture.key').chmod(0o600)
        for _attempt in range(2):
            sent, status, output, error = exchange(root, certs, pins, target, inbox, evidence)
            assert sent.returncode == status == 0, (sent.stderr, error)
            assert json.loads(sent.stdout)['stored'] and json.loads(output)['stored']
            assert not json.loads(output)['safeToActivate']
        for kwargs in ({'pin': '0' * 64}, {'server_name': 'wrong.example'}):
            sent, status, _output, _error = exchange(root, certs, pins, target, inbox, evidence, **kwargs)
            assert sent.returncode != 0 and status != 0
        invalid = root / 'bad-target'
        invalid.mkdir(mode=0o700)
        invalid_identity = subprocess.run([sys.executable, str(COMMAND), 'receive',
            *common(root, certs, 'server', pins[1]), '--port', '0', '--destination-dir', str(invalid),
            '--target', FIXTURE.SOURCE_ZONE], text=True, capture_output=True, timeout=10)
        assert invalid_identity.returncode != 0 and not invalid_identity.stdout and not list(invalid.iterdir())
        (certs / 'client.key').chmod(0o644)
        process, port = receiver(root, certs, pins, invalid)
        sent = sender(root, certs, pins, port, inbox, evidence)
        assert sent.returncode != 0
        process.terminate()
        process.communicate(timeout=10)
        assert not list(invalid.iterdir())
        (certs / 'client.key').chmod(0o600)
        process, port = receiver(root, certs, pins, invalid)
        with socket.create_connection(('127.0.0.1', port), timeout=5):
            _output, _error = process.communicate(timeout=15)
        assert process.returncode != 0 and not list(invalid.iterdir())
    print('one-shot legacy transfer passed pinned mTLS, protected files, replay and handshake interruption')


if __name__ == '__main__':
    run()
