#!/usr/bin/env python3
"""Exercise the root-only backup transfer commands over loopback mutual TLS."""
import importlib.util
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile

import t4panel_backup_transfer_command as command

def module(filename):
    spec = importlib.util.spec_from_file_location('backup_transfer_fixture', Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


FIXTURE = module('test-backup-transfer.py')
COMMAND = Path(command.__file__)


def common(root, certs, role, pin):
    return ['--bot-id', FIXTURE.BOT, '--source', FIXTURE.SOURCE, '--target', FIXTURE.TARGET,
            '--operation', FIXTURE.OPERATION, '--epoch', str(FIXTURE.EPOCH), '--key-file', str(root / 'backup.key'),
            '--ca', str(certs / 'ca.pem'), '--certificate', str(certs / (role + '.pem')),
            '--private-key', str(certs / (role + '.key')), '--peer-sha256', pin,
            '--address', '127.0.0.1', '--timeout', '10']


def receiver(root, certs, pins, destination):
    args = [sys.executable, str(COMMAND), 'receive', *common(root, certs, 'server', pins[1]),
            '--port', '0', '--destination-dir', str(destination)]
    process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    selector = selectors.DefaultSelector()
    try:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(15):
            raise RuntimeError('backup receiver did not report readiness')
        ready = json.loads(process.stdout.readline())
        assert ready['listening'] and not ready['safeToActivate']
        return process, ready['port']
    except BaseException:
        process.kill()
        process.communicate(timeout=10)
        raise
    finally:
        selector.close()


def sender(root, certs, pins, port, backup, *, pin=None, server_name='zone.test'):
    args = [sys.executable, str(COMMAND), 'send', *common(root, certs, 'client', pin or pins[0]),
            '--port', str(port), '--server-name', server_name, '--bundle-dir', str(backup)]
    return subprocess.run(args, text=True, capture_output=True, timeout=30)


def exchange(root, certs, pins, destination, backup, **kwargs):
    process, port = receiver(root, certs, pins, destination)
    try:
        sent = sender(root, certs, pins, port, backup, **kwargs)
        output, error = process.communicate(timeout=30)
        return sent, process.returncode, output, error
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)


def run():
    if os.geteuid() != 0:
        raise RuntimeError('backup transfer command fixture requires isolated root CI')
    with tempfile.TemporaryDirectory(prefix='t4panel-backup-command-') as name:
        root = Path(name)
        backup = FIXTURE.fixture(root)
        certs, destination = root / 'certs', root / 'destination'
        certs.mkdir(mode=0o700)
        destination.mkdir(mode=0o700)
        _server, _client, pins = FIXTURE.TLS.certificates(certs)
        for path in certs.iterdir():
            path.chmod(0o600)
        (root / 'backup.key').write_bytes(FIXTURE.KEY)
        (root / 'backup.key').chmod(0o600)
        for _attempt in range(2):
            sent, status, output, error = exchange(root, certs, pins, destination, backup)
            assert sent.returncode == status == 0, (sent.stderr, error)
            assert json.loads(sent.stdout)['stored'] and json.loads(output)['stored']
            assert not json.loads(output)['safeToActivate']
        for kwargs in ({'pin': '0' * 64}, {'server_name': 'wrong.example'}):
            sent, status, _output, _error = exchange(root, certs, pins, destination, backup, **kwargs)
            assert sent.returncode != 0 and status != 0
        (certs / 'client.key').chmod(0o644)
        process, port = receiver(root, certs, pins, destination)
        try:
            sent = sender(root, certs, pins, port, backup)
            assert sent.returncode != 0
        finally:
            process.terminate()
            process.communicate(timeout=10)
    print('backup commands passed mTLS, hostname, private credential and repeat-transfer checks')


if __name__ == '__main__':
    run()
