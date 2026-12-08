#!/usr/bin/env python3
"""Exercise the complete offline recovery-set commands over loopback mTLS."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import t4panel_recovery_pair as pair


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


PAIR = module('recovery_pair_fixture', 'test-recovery-pair.py')
COMMAND = module('backup_command_fixture', 'test-backup-transfer-command.py')
COMMAND.COMMAND = Path(pair.__file__).with_name('transfer-recovery-pair.py')


def exchange(root, certs, pins, destination, bundle, snapshot, *, pin=None, server_name='zone.test'):
    process, port = COMMAND.receiver(root, certs, pins, destination)
    try:
        args = [sys.executable, str(COMMAND.COMMAND), 'send', *COMMAND.common(root, certs, 'client', pin or pins[0]),
                '--port', str(port), '--server-name', server_name, '--bundle-dir', str(bundle),
                '--journal-snapshot', str(snapshot)]
        sent = subprocess.run(args, text=True, capture_output=True, timeout=30)
        output, error = process.communicate(timeout=30)
        return sent, process.returncode, output, error
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)


def run():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-recovery-command-') as name:
        root = Path(name)
        bundle, data = PAIR.BACKUP.fixture(root), PAIR.snapshot(root)
        certs, destination = root / 'certs', root / 'destination'
        certs.mkdir(mode=0o700)
        destination.mkdir(mode=0o700)
        _server, _client, pins = PAIR.BACKUP.TLS.certificates(certs)
        for path in certs.iterdir():
            path.chmod(0o600)
        key, snapshot = root / 'backup.key', root / 'journal.json'
        key.write_bytes(PAIR.KEY)
        key.chmod(0o600)
        snapshot.write_bytes(data)
        snapshot.chmod(0o600)
        for _ in range(2):
            sent, status, output, error = exchange(root, certs, pins, destination, bundle, snapshot)
            assert sent.returncode == status == 0, (sent.stderr, error)
            assert json.loads(sent.stdout)['stored'] and json.loads(output)['stored']
            assert not json.loads(output)['safeToActivate']
        for kwargs in ({'pin': '0' * 64}, {'server_name': 'wrong.example'}):
            sent, status, _output, _error = exchange(root, certs, pins, destination, bundle, snapshot, **kwargs)
            assert sent.returncode != 0 and status != 0
    print('recovery-set commands passed authenticated transfer, replay and peer validation')


if __name__ == '__main__':
    run()
