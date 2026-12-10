#!/usr/bin/env python3
"""Exercise update-control routes through a disposable agent and Unix bridge."""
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
from threading import Event, Thread
import time

BOT, PEER = '8863203143', '8973044179'
KEY = b'k' * 32
SOCKET_DIR = Path('/run/t4panel-lifecycle')
SOCKET = SOCKET_DIR / 'updates-control.sock'


def grant(bot):
    now = int(time.time())
    claims = f'zone:{bot}:pizza:{now + 1800}:{now + 3600}'
    return claims + '.' + hmac.new(KEY, claims.encode(), hashlib.sha256).hexdigest()


def request(port, method, path, credential, payload=None):
    connection = HTTPConnection('127.0.0.1', port, timeout=5)
    headers = {'Authorization': 'Bearer ' + credential}
    body = None
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        body = json.dumps(payload)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def bridge(listener, calls, done):
    listener.settimeout(0.2)
    while not done.is_set():
        try:
            connection, _ = listener.accept()
        except TimeoutError:
            continue
        with connection:
            with connection.makefile('rb') as source:
                document = json.loads(source.readline(257))
            calls.append(document)
            if document['action'] == 'list':
                data = {'botId': document['botId'], 'uncertain': [{'updateId': '9223372036854775807',
                        'startedAt': 1}], 'unverifiedReceipts': [{'updateId': '42', 'completedAt': 2}], 'limitedTo': 100}
            elif document['action'] == 'status':
                data = {'botId': document['botId'], 'inbox': {'total': 1, 'queued': 0, 'leased': 1,
                        'uncertain': 1, 'unverifiedReceipts': 1}, 'worker': {'state': 'idle', 'updatedAt': 100,
                        'lastSuccessMs': 42, 'lastSuccessAt': 99}}
            else:
                data = {'botId': document['botId'], 'updateId': document['updateId'], 'decision': document['action']}
            connection.sendall((json.dumps({'ok': True, 'data': data}) + '\n').encode())


def run(binary):
    if os.geteuid() != 0:
        raise RuntimeError('this disposable fixture requires root')
    created = not SOCKET_DIR.exists()
    SOCKET_DIR.mkdir(mode=0o755, exist_ok=True)
    if os.path.lexists(SOCKET):
        raise RuntimeError('refusing to replace an existing update control socket')
    done, calls = Event(), []
    try:
        with tempfile.TemporaryDirectory(prefix='t4panel-update-http-') as name, \
             socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(SOCKET))
            listener.listen(4)
            worker = Thread(target=bridge, args=(listener, calls, done), daemon=True)
            worker.start()
            with socket.socket() as reservation:
                reservation.bind(('127.0.0.1', 0))
                port = reservation.getsockname()[1]
            env = {key: value for key, value in os.environ.items() if not key.startswith('T4PANEL_AGENT_')}
            env.update({'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': 'a' * 64,
                        'T4PANEL_AGENT_ZONE': 'pizza', 'T4PANEL_AGENT_GRANT_KEY': KEY.hex(),
                        'T4PANEL_AGENT_FILE_ROOT': name})
            process = subprocess.Popen([binary, 'serve'], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                path = f'/v1/php/{BOT}/updates/uncertain'
                for _ in range(100):
                    try:
                        status, data = request(port, 'GET', path, grant(BOT))
                        break
                    except OSError:
                        if process.poll() is not None:
                            raise RuntimeError('agent exited before startup')
                        time.sleep(0.05)
                else:
                    raise RuntimeError('agent did not start')
                assert status == 200 and json.loads(data)['uncertain'][0]['updateId'] == '9223372036854775807'
                assert json.loads(data)['unverifiedReceipts'][0]['updateId'] == '42'
                assert request(port, 'GET', path, grant(PEER))[0] == 401
                status, data = request(port, 'GET', f'/v1/php/{BOT}/updates/status', grant(BOT))
                assert status == 200 and json.loads(data)['worker']['lastSuccessMs'] == 42
                payload = {'updateId': '9223372036854775807', 'decision': 'retry'}
                status, data = request(port, 'POST', path, grant(BOT), payload)
                assert status == 200 and json.loads(data)['updateId'] == payload['updateId']
                assert request(port, 'POST', path, grant(BOT), {'updateId': '01', 'decision': 'retry'})[0] == 400
                assert len(calls) == 3 and calls[-1]['updateId'] == payload['updateId']
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
                if process.stderr:
                    process.stderr.close()
                done.set()
                worker.join(timeout=5)
    finally:
        SOCKET.unlink(missing_ok=True)
        if created:
            SOCKET_DIR.rmdir()
    print('agent update routes, bot-scoped authorization and exact IDs passed')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: test-update-control-http.py AGENT_BINARY')
    run(str(Path(sys.argv[1]).resolve()))
