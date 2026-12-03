#!/usr/bin/env python3
"""Exercise opt-in per-bot epoch revocation against a disposable agent."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from t4panel_access_epoch import set_epoch as provision_epoch

SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-access-gate-http.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def set_epoch(root, bot, value):
    temporary = root / (bot + '.new')
    temporary.write_text(value)
    temporary.chmod(0o644)
    os.replace(temporary, root / (bot + '.epoch'))


def run(binary):
    if os.geteuid() != 0:
        raise RuntimeError('this disposable fixture requires root')
    with tempfile.TemporaryDirectory(prefix='t4panel-epoch-http-') as name:
        root = Path(name) / 'epochs'
        root.mkdir(mode=0o755)
        first, peer = FIXTURE.BOTS
        for bot in (first, peer):
            provision_epoch(bot, root, None, 1)
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        env = {key: value for key, value in os.environ.items() if not key.startswith('T4PANEL_AGENT_')}
        env.update({'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': 'a' * 64,
                    'T4PANEL_AGENT_ZONE': 'pizza', 'T4PANEL_AGENT_GRANT_KEY': FIXTURE.KEY.hex(),
                    'T4PANEL_AGENT_ACCESS_EPOCH_ROOT': str(root)})
        process = subprocess.Popen([binary, 'serve'], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            now = int(time.time())
            exchange = lambda bot, epoch: FIXTURE.token(f'exchange2:{bot}:pizza:{epoch}:{now + 30}:{now + 28700}')
            for _ in range(100):
                try:
                    status, payload = FIXTURE.request(port, 'POST', '/v1/session/refresh', exchange(first, 1))
                    break
                except OSError:
                    if process.poll() is not None:
                        raise RuntimeError('agent exited before startup')
                    time.sleep(0.05)
            else:
                raise RuntimeError('agent did not start')
            assert status == 200
            old = json.loads(payload)['accessToken']
            assert old.startswith('zone2:' + first + ':pizza:1:')
            legacy = FIXTURE.token(f'exchange:{first}:pizza:{now + 30}:{now + 28700}')
            assert FIXTURE.request(port, 'POST', '/v1/session/refresh', legacy)[0] == 401
            grant = FIXTURE.token(f'v1:{first}:pizza:files:{now + 30}')
            assert FIXTURE.request(port, 'GET', f'/v1/read-access/{first}/files', grant)[0] == 401
            provision_epoch(first, root, 1, 2)
            assert FIXTURE.request(port, 'POST', '/v1/session/refresh', old)[0] == 401
            assert FIXTURE.request(port, 'POST', '/v1/session/refresh', exchange(first, 1))[0] == 401
            assert FIXTURE.request(port, 'POST', '/v1/session/refresh', exchange(first, 2))[0] == 200
            assert FIXTURE.request(port, 'POST', '/v1/session/refresh', exchange(peer, 1))[0] == 200
            set_epoch(root, first, '02\n')
            assert FIXTURE.request(port, 'POST', '/v1/session/refresh', exchange(first, 2))[0] == 401
            assert FIXTURE.request(port, 'POST', '/v1/session/refresh', exchange(peer, 1))[0] == 200
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
            if process.stderr:
                process.stderr.close()
    print('local agent rejects old epochs and keeps peer sessions available')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: test-access-epoch-http.py AGENT_BINARY')
    run(str(Path(sys.argv[1]).resolve()))
