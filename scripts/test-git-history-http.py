#!/usr/bin/env python3
"""Exercise the packaged HTTP route with a disposable agent and Unix bridge."""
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

BOT, PEER, THIRD, KEY = '8863203143', '8973044179', '7654321098', b'k' * 32
DIRECTORY = Path('/run/t4panel-lifecycle')
SOCKET = DIRECTORY / 'git-history.sock'


def grant(bot, zone='pizza'):
    now = int(time.time())
    claims = f'zone:{bot}:{zone}:{now + 1800}:{now + 3600}'
    return claims + '.' + hmac.new(KEY, claims.encode(), hashlib.sha256).hexdigest()


def request(port, path, token, document=None):
    connection = HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        headers = {'Authorization': 'Bearer ' + token}
        if document is not None:
            headers['Content-Type'] = 'application/json'
        connection.request('POST' if document is not None else 'GET', path,
                           body=json.dumps(document) if document is not None else None, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def bridge(listener, calls, done, held, release):
    listener.settimeout(0.2)
    while not done.is_set():
        try:
            connection, _ = listener.accept()
        except TimeoutError:
            continue
        with connection:
            with connection.makefile('rb') as source:
                document = json.loads(source.readline(9501))
            calls.append(document)
            if document.get('cursor') == 'a' * 40 + ':100':
                held.set()
                release.wait(5)
            if document.get('action') == 'preview':
                result = {'botId': document['botId'], 'state': 'ready', 'commit': document['commit'],
                          'path': document['path'], 'content': 'Zml4dHVyZQ=='}
            elif document.get('action') == 'changes':
                result = {'botId': document['botId'], 'state': 'ready', 'truncated': False,
                          'changes': [{'path': 'fixture.php', 'index': ' ', 'worktree': 'M'}]}
            else:
                result = {'botId': document['botId'], 'state': 'ready', 'nextCursor': None, 'truncated': False,
                          'commits': [{'id': 'a' * 40, 'committedAt': 1, 'author': 'owner', 'subject': 'fixture'}]}
            connection.sendall((json.dumps({'ok': True, 'data': result}) + '\n').encode())


def run(binary):
    if os.geteuid() != 0:
        raise RuntimeError('this disposable fixture requires root')
    created = not DIRECTORY.exists()
    DIRECTORY.mkdir(mode=0o755, exist_ok=True)
    if os.path.lexists(SOCKET):
        raise RuntimeError('refusing to replace an existing socket')
    done, held, release, calls = Event(), Event(), Event(), []
    try:
        with tempfile.TemporaryDirectory(prefix='t4panel-git-http-') as name, \
             socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(SOCKET))
            listener.listen(4)
            worker = Thread(target=bridge, args=(listener, calls, done, held, release), daemon=True)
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
                verify(port, process, calls, held, release)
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
            DIRECTORY.rmdir()
    print('packaged agent Git history route and owner isolation passed')


def verify(port, process, calls, held, release):
    path = f'/v1/git/{BOT}/history'
    for _ in range(100):
        try:
            status, data = request(port, path, grant(BOT))
            break
        except OSError:
            if process.poll() is not None:
                raise RuntimeError('agent exited before startup')
            time.sleep(0.05)
    else:
        raise RuntimeError('agent did not start')
    assert status == 200 and json.loads(data)['commits'][0]['subject'] == 'fixture'
    assert request(port, path, grant(PEER))[0] == 401
    assert request(port, path, grant(BOT, 'other'))[0] == 401
    assert request(port, path + '?cursor=../../other', grant(BOT))[0] == 400
    assert request(port, path + '?unknown=true', grant(BOT))[0] == 400
    cursor = 'a' * 40 + ':50'
    assert request(port, path + '?cursor=' + cursor, grant(BOT))[0] == 200
    third_path = f'/v1/git/{THIRD}/history'
    assert request(port, third_path, grant(THIRD))[0] == 200
    assert request(port, third_path, grant(BOT))[0] == 401
    changed = f'/v1/git/{BOT}/changes'
    status, data = request(port, changed, grant(BOT))
    assert status == 200 and json.loads(data)['changes'][0]['path'] == 'fixture.php'
    assert request(port, changed, grant(PEER))[0] == 401
    assert request(port, changed + '?unexpected=1', grant(BOT))[0] == 400
    assert request(port, f'/v1/git/{THIRD}/changes', grant(THIRD))[0] == 200
    assert request(port, f'/v1/git/{THIRD}/changes', grant(BOT))[0] == 401
    preview = f'/v1/git/{BOT}/preview'
    selection = {'commit': 'a' * 40, 'path': 'nested/fixture.php'}
    status, data = request(port, preview, grant(BOT), selection)
    assert status == 200 and json.loads(data)['content'] == 'Zml4dHVyZQ=='
    assert request(port, preview, grant(PEER), selection)[0] == 401
    assert request(port, preview + '?unknown=1', grant(BOT), selection)[0] == 400
    assert request(port, preview, grant(BOT), {**selection, 'path': '../secret'})[0] == 400
    assert request(port, preview, grant(BOT), {**selection, 'commit': 'HEAD'})[0] == 400
    assert request(port, preview, grant(BOT), {**selection, 'extra': True})[0] == 422
    assert calls == [{'botId': BOT, 'cursor': None}, {'botId': BOT, 'cursor': cursor},
                     {'botId': THIRD, 'cursor': None}, {'botId': BOT, 'action': 'changes'},
                     {'botId': THIRD, 'action': 'changes'},
                     {'botId': BOT, 'action': 'preview', **selection}]
    responses = []
    def blocked_request():
        responses.append(request(port, path + '?cursor=' + 'a' * 40 + ':100', grant(BOT))[0])
    workers = [Thread(target=blocked_request) for _ in range(3)]
    try:
        for worker in workers:
            worker.start()
        assert held.wait(3)
        for _ in range(100):
            if 429 in responses:
                break
            time.sleep(0.02)
        assert 429 in responses, 'excess concurrent request must be rejected'
    finally:
        release.set()
        for worker in workers:
            worker.join(timeout=6)
    assert sorted(responses) == [200, 200, 429]


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: test-git-history-http.py AGENT_BINARY')
    run(str(Path(sys.argv[1]).resolve()))
