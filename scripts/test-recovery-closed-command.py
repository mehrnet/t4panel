#!/usr/bin/env python3
"""Exercise the closed recovery transport commands over loopback mutual TLS."""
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


FIXTURE = load('closed_command_fixture', 'test-recovery-closed-tls.py')
COMMAND = Path(__file__).with_name('transfer-recovery-pair.py')


def common(root, certs, role, pin):
    return ['--bot-id', FIXTURE.BOT, '--source', FIXTURE.SOURCE, '--target', FIXTURE.TARGET,
            '--operation', FIXTURE.OPERATION, '--epoch', str(FIXTURE.EPOCH), '--key-file', str(root / 'key'),
            '--ca', str(certs / 'ca.pem'), '--certificate', str(certs / (role + '.pem')),
            '--private-key', str(certs / (role + '.key')), '--peer-sha256', pin,
            '--address', '127.0.0.1', '--timeout', '10', '--webhook-config-dir', str(root / 'config')]


def exchange(root, certs, pins, destination, source_set, *, pin=None):
    receiver = [sys.executable, str(COMMAND), 'receive-closed-complete', *common(root, certs, 'server', pins[1]),
                '--port', '0', '--destination-dir', str(destination)]
    process = subprocess.Popen(receiver, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    selector = selectors.DefaultSelector()
    try:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(15):
            raise RuntimeError('closed recovery receiver did not report readiness')
        ready = json.loads(process.stdout.readline())
        assert ready['listening'] and not ready['safeToActivate']
        sender = [sys.executable, str(COMMAND), 'send-closed-complete', *common(root, certs, 'client', pin or pins[0]),
                  '--port', str(ready['port']), '--server-name', 'zone.test', '--capture-dir', str(source_set)]
        sent = subprocess.run(sender, text=True, capture_output=True, timeout=30)
        output, error = process.communicate(timeout=30)
        assert FIXTURE.TOKEN not in sent.stdout + sent.stderr + output + error
        return sent, process.returncode, output, error
    finally:
        selector.close()
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-closed-command-') as name:
        root = Path(name)
        source = FIXTURE.fixture(root / 'source')
        certs, destination, config = (root / part for part in ('certs', 'destination', 'config'))
        for path in (certs, destination, config):
            path.mkdir(mode=0o700)
        _server, _client, pins = FIXTURE.INBOX.TLS.certificates(certs)
        for path in certs.iterdir():
            path.chmod(0o600)
        (root / 'key').write_bytes(FIXTURE.KEY)
        (root / 'key').chmod(0o600)
        settings = {'schema': 1, 'botId': FIXTURE.BOT, 'token': FIXTURE.TOKEN,
                    'target': 'http://127.0.0.1:8080/bot', 'apiHost': '127.0.0.1', 'apiPort': 48081}
        path = config / (FIXTURE.BOT + '.json')
        path.write_text(json.dumps(settings))
        path.chmod(0o600)
        for reused in (False, True):
            sent, status, output, error = exchange(root, certs, pins, destination, source)
            assert sent.returncode == status == 0, (sent.stderr, error)
            assert json.loads(sent.stdout)['reused'] == json.loads(output)['reused'] == reused
            assert not json.loads(output)['safeToActivate']
        sent, status, _output, _error = exchange(root, certs, pins, destination, source, pin='0' * 64)
        assert sent.returncode != 0 and status != 0
    print('closed recovery commands passed mutual TLS, secrecy and idempotent retry checks')


if __name__ == '__main__':
    main()
