#!/usr/bin/env python3
"""Exercise the complete recovery-set commands over loopback mutual TLS."""
import importlib.util
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIXTURE = load('full_transport_fixture', 'test-recovery-inbox-tls.py')
COMMAND = Path(__file__).with_name('transfer-recovery-pair.py')


def common(root, certs, role, pin):
    return ['--bot-id', FIXTURE.BOT, '--source', FIXTURE.SOURCE, '--target', FIXTURE.TARGET,
            '--operation', FIXTURE.OPERATION, '--epoch', str(FIXTURE.EPOCH), '--key-file', str(root / 'key'),
            '--ca', str(certs / 'ca.pem'), '--certificate', str(certs / (role + '.pem')),
            '--private-key', str(certs / (role + '.key')), '--peer-sha256', pin,
            '--address', '127.0.0.1', '--timeout', '10']


def receiver(root, certs, pins, destination):
    args = [sys.executable, str(COMMAND), 'receive-with-inbox', *common(root, certs, 'server', pins[1]),
            '--port', '0', '--destination-dir', str(destination)]
    process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    selector = selectors.DefaultSelector()
    try:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(15):
            raise RuntimeError('full recovery receiver did not report readiness')
        ready = json.loads(process.stdout.readline())
        assert ready['listening'] and not ready['safeToActivate']
        return process, ready['port']
    except BaseException:
        process.kill()
        process.communicate(timeout=10)
        raise
    finally:
        selector.close()


def sender(root, certs, pins, port, source_set, *, pin=None, server_name='zone.test'):
    args = [sys.executable, str(COMMAND), 'send-with-inbox', *common(root, certs, 'client', pin or pins[0]),
            '--port', str(port), '--server-name', server_name, '--capture-dir', str(source_set)]
    return subprocess.run(args, text=True, capture_output=True, timeout=30)


def exchange(root, certs, pins, destination, source_set, **kwargs):
    process, port = receiver(root, certs, pins, destination)
    try:
        sent = sender(root, certs, pins, port, source_set, **kwargs)
        output, error = process.communicate(timeout=30)
        return sent, process.returncode, output, error
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)


def run():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-recovery-inbox-command-') as name:
        root = Path(name)
        source_set = FIXTURE.fixture(root / 'source')
        certs, destination = root / 'certs', root / 'destination'
        certs.mkdir(mode=0o700)
        destination.mkdir(mode=0o700)
        _server, _client, pins = FIXTURE.TLS.certificates(certs)
        for path in certs.iterdir():
            path.chmod(0o600)
        (root / 'key').write_bytes(FIXTURE.KEY)
        (root / 'key').chmod(0o600)
        for reused in (False, True):
            sent, status, output, error = exchange(root, certs, pins, destination, source_set)
            assert sent.returncode == status == 0, (sent.stderr, error)
            assert json.loads(sent.stdout)['reused'] == json.loads(output)['reused'] == reused
            assert not json.loads(output)['safeToActivate']
        for options in ({'pin': '0' * 64}, {'server_name': 'wrong.example'}):
            sent, status, _output, _error = exchange(root, certs, pins, destination, source_set, **options)
            assert sent.returncode != 0 and status != 0
        (certs / 'client.key').chmod(0o644)
        process, port = receiver(root, certs, pins, destination)
        try:
            assert sender(root, certs, pins, port, source_set).returncode != 0
        finally:
            process.terminate()
            process.communicate(timeout=10)
    print('full recovery commands passed mutual TLS, credential and idempotent retry checks')


if __name__ == '__main__':
    run()
