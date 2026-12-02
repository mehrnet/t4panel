#!/usr/bin/env python3
"""Exercise the access fence against a disposable local agent process."""
import hashlib
import hmac
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

from t4panel_access_gate import set_denied

BOTS = ('8863203143', '8973044179')
KEY = b'k' * 32


def token(claims):
    tag = hmac.new(KEY, claims.encode(), hashlib.sha256).hexdigest()
    return claims + '.' + tag


def request(port, method, path, credential):
    connection = HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        connection.request(method, path, headers={'Authorization': 'Bearer ' + credential})
        response = connection.getresponse()
        data = response.read()
        return response.status, data
    finally:
        connection.close()


def run(binary):
    if os.geteuid() != 0:
        raise RuntimeError('this disposable fixture requires root')
    with tempfile.TemporaryDirectory(prefix='t4panel-access-http-') as name:
        root = Path(name) / 'gate'
        root.mkdir(mode=0o755)
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        env = {key: value for key, value in os.environ.items() if not key.startswith('T4PANEL_AGENT_')}
        env.update({'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': 'a' * 64,
                    'T4PANEL_AGENT_ZONE': 'pizza', 'T4PANEL_AGENT_GRANT_KEY': KEY.hex(),
                    'T4PANEL_AGENT_ACCESS_GATE_ROOT': str(root)})
        process = subprocess.Popen([binary, 'serve'], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            now = int(time.time())
            exchanges = {bot: token(f'exchange:{bot}:pizza:{now + 30}:{now + 28700}') for bot in BOTS}
            for _ in range(100):
                try:
                    status, payload = request(port, 'POST', '/v1/session/refresh', exchanges[BOTS[0]])
                    break
                except OSError:
                    if process.poll() is not None:
                        raise RuntimeError('agent exited before startup')
                    time.sleep(0.05)
            else:
                raise RuntimeError('agent did not start')
            assert status == 200
            old_session = json.loads(payload)['accessToken']
            grants = {bot: token(f'v1:{bot}:pizza:files:{now + 30}') for bot in BOTS}
            assert request(port, 'GET', f'/v1/read-access/{BOTS[0]}/files', grants[BOTS[0]])[0] == 204
            set_denied(BOTS[0], root, True)
            assert request(port, 'POST', '/v1/session/refresh', old_session)[0] == 401
            assert request(port, 'POST', '/v1/session/refresh', exchanges[BOTS[0]])[0] == 401
            assert request(port, 'GET', f'/v1/read-access/{BOTS[0]}/files', grants[BOTS[0]])[0] == 401
            assert request(port, 'POST', '/v1/session/refresh', exchanges[BOTS[1]])[0] == 200
            assert request(port, 'GET', f'/v1/read-access/{BOTS[1]}/files', grants[BOTS[1]])[0] == 204
            set_denied(BOTS[0], root, False)
            assert request(port, 'POST', '/v1/session/refresh', old_session)[0] == 200
            root.rename(root.with_name('offline'))
            assert request(port, 'POST', '/v1/session/refresh', exchanges[BOTS[1]])[0] == 401
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
            if process.stderr:
                process.stderr.close()
    print('live local agent access fencing, legacy grants and peer isolation passed')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: test-access-gate-http.py AGENT_BINARY')
    run(str(Path(sys.argv[1]).resolve()))
