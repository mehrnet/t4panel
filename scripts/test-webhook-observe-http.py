#!/usr/bin/env python3
"""Exercise the isolated observer through a real agent, bridge and fake local API."""
import hashlib
import hmac
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
from types import SimpleNamespace

from t4panel_scheduler_control import control_lock
from t4panel_webhook_observe import observe
from webhook_observe_test_bridge import bridge_fixture, bridge_loop, validate_bridge

BOT, PEER = '8863203143', '8973044179'
TOKEN = BOT + ':' + 'A' * 24
TARGET = 'http://127.0.0.1:18080/hook'
OTHER = 'http://127.0.0.1:18081/private-token'
KEY = b'k' * 32
SOCKET = Path('/run/t4panel-webhook-observe.sock')
ROOT = Path(__file__).resolve().parents[1]


def signed(claims):
    return claims + '.' + hmac.new(KEY, claims.encode(), hashlib.sha256).hexdigest()


def owner(bot):
    now = int(time.time())
    return signed(f'zone:{bot}:pizza:{now + 1800}:{now + 3600}')


def read_grant(bot):
    return signed(f'v1:{bot}:pizza:files:{int(time.time()) + 25}')


def request(port, bot, credential):
    connection = HTTPConnection('127.0.0.1', port, timeout=8)
    try:
        connection.request('GET', f'/v1/php/{bot}/runtime',
                           headers={'Authorization': 'Bearer ' + credential})
        result = connection.getresponse()
        return result.status, result.read()
    finally:
        connection.close()


class LocalAPI(BaseHTTPRequestHandler):
    def log_message(self, _format, *args):
        pass

    def do_POST(self):
        bot, method = self.path.removeprefix('/bot').split('/')
        bot = bot.split(':')[0]
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append((bot, method, body))
        if self.server.hold == bot:
            self.server.waiting.set()
            self.server.release.wait(5)
        if self.server.fail:
            self.send_response(503)
            self.end_headers()
            return
        content = json.dumps({'ok': True, 'result': {'url': self.server.urls[bot],
                             'pending_update_count': self.server.pending[bot]}}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def verify_concurrency(port, server, observed):
    server.hold = BOT
    with ThreadPoolExecutor(max_workers=2) as pool:
        held = pool.submit(request, port, BOT, owner(BOT))
        try:
            assert server.waiting.wait(5)
            before = observed.count(BOT)
            waiting = pool.submit(request, port, BOT, owner(BOT))
            time.sleep(.15)
            assert not waiting.done()
            assert observed.count(BOT) == before
            assert json.loads(request(port, PEER, owner(PEER))[1])['webhook']['urlState'] == 'other'
        finally:
            server.release.set()
        assert json.loads(held.result(timeout=5)[1])['webhook']['urlState'] == 'absent'
        assert json.loads(waiting.result(timeout=5)[1])['webhook']['urlState'] == 'absent'
    server.waiting.clear()
    server.release.clear()
    server.finished.clear()
    with ThreadPoolExecutor(max_workers=1) as pool:
        started = time.monotonic()
        held = pool.submit(request, port, BOT, owner(BOT))
        try:
            assert server.waiting.wait(5)
            assert json.loads(held.result(timeout=8)[1])['webhook'] == {'health': 'unknown'}
            assert 2 <= time.monotonic() - started < 7
            assert json.loads(request(port, PEER, owner(PEER))[1])['webhook']['urlState'] == 'other'
        finally:
            server.release.set()
        assert server.finished.wait(5)
    server.hold = None


def exercise(port, server, state, bridge, observed):
    status, payload = request(port, BOT, owner(BOT))
    assert status == 200
    result = json.loads(payload)['webhook']
    assert result['health'] == 'unknown' and result['urlState'] == 'matching'
    assert result['pendingUpdates'] == 3 and abs(result['observedAt'] - int(time.time())) < 5
    assert TOKEN.encode() not in payload and TARGET.encode() not in payload
    calls = len(server.calls)
    assert request(port, PEER, owner(BOT))[0] == 401
    status, payload = request(port, BOT, read_grant(BOT))
    assert status == 200 and json.loads(payload)['webhook'] == {'health': 'unknown'}
    assert len(server.calls) == calls
    server.urls[PEER] = OTHER
    status, payload = request(port, PEER, owner(PEER))
    assert status == 200 and json.loads(payload)['webhook']['urlState'] == 'other'
    assert OTHER.encode() not in payload
    server.urls[BOT] = ''
    assert json.loads(request(port, BOT, owner(BOT))[1])['webhook']['urlState'] == 'absent'
    marker = state / (BOT + '.migration-intent')
    marker.touch(mode=0o600)
    before = len(server.calls)
    assert json.loads(request(port, BOT, owner(BOT))[1])['webhook'] == {'health': 'unknown'}
    assert len(server.calls) == before
    assert json.loads(request(port, PEER, owner(PEER))[1])['webhook']['urlState'] == 'other'
    marker.unlink()
    verify_concurrency(port, server, observed)
    with control_lock(BOT, root=state, owner=os.geteuid()):
        before = len(server.calls)
        assert json.loads(request(port, BOT, owner(BOT))[1])['webhook'] == {'health': 'unknown'}
        assert len(server.calls) == before
    server.fail = True
    assert json.loads(request(port, BOT, owner(BOT))[1])['webhook'] == {'health': 'unknown'}
    server.fail = False
    assert all(method == 'getWebhookInfo' and data == {} for _, method, data in server.calls)
    bridge.pwd.getpwnam = lambda _name: SimpleNamespace(pw_uid=os.geteuid() + 1)
    before = len(server.calls)
    assert json.loads(request(port, BOT, owner(BOT))[1])['webhook'] == {'health': 'unknown'}
    assert len(server.calls) == before


def setup_config(name, server):
    root = Path(name)
    config, state = root / 'config', root / 'state'
    config.mkdir(mode=0o700)
    state.mkdir(mode=0o755)
    for bot in (BOT, PEER):
        path = config / (bot + '.json')
        path.write_text(json.dumps({'schema': 1, 'botId': bot, 'token': bot + ':' + 'A' * 24,
            'target': TARGET, 'apiHost': '127.0.0.1', 'apiPort': server.server_port}))
        path.chmod(0o600)
    return config, state


def start_agent(binary, name):
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
    env = {key: value for key, value in os.environ.items() if not key.startswith('T4PANEL_AGENT_')}
    env.update({'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': 'a' * 64,
                'T4PANEL_AGENT_ZONE': 'pizza', 'T4PANEL_AGENT_GRANT_KEY': KEY.hex(),
                'T4PANEL_AGENT_FILE_ROOT': name})
    process = subprocess.Popen([binary, 'serve'], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return process, port


def await_agent(port, process):
    for _ in range(100):
        try:
            request(port, BOT, read_grant(BOT))
            return
        except OSError:
            if process.poll() is not None:
                raise RuntimeError('agent exited before startup')
            time.sleep(.05)
    raise RuntimeError('agent did not start')


def exercise_fixture(binary, bridge_path, server, name, listener):
    config, state = setup_config(name, server)
    bridge = bridge_fixture(bridge_path)
    validate_bridge(bridge)
    listener.bind(str(SOCKET))
    listener.listen(4)
    observed, stop = [], Event()
    def observer(bot):
        observed.append(bot)
        try:
            return observe(bot, root=config, state_root=state, owner=os.geteuid())
        finally:
            if bot == BOT:
                server.finished.set()
    worker = Thread(target=bridge_loop, args=(listener, stop, bridge, observer), daemon=True)
    worker.start()
    process = None
    try:
        process, port = start_agent(binary, name)
        await_agent(port, process)
        exercise(port, server, state, bridge, observed)
        SOCKET.unlink()
        assert json.loads(request(port, BOT, owner(BOT))[1])['webhook'] == {'health': 'unknown'}
    finally:
        if process:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
            if process.stderr:
                process.stderr.close()
        stop.set()
        worker.join(timeout=3)


def run(binary, bridge_path):
    if os.geteuid() != 0 or os.path.lexists(SOCKET):
        raise RuntimeError('requires an isolated root runner without the observation socket')
    server = ThreadingHTTPServer(('127.0.0.1', 0), LocalAPI)
    server.calls, server.fail = [], False
    server.hold, server.waiting, server.release, server.finished = None, Event(), Event(), Event()
    server.urls, server.pending = {BOT: TARGET, PEER: TARGET}, {BOT: 3, PEER: 7}
    api_thread = Thread(target=server.serve_forever, daemon=True)
    api_thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix='t4panel-observer-') as name, \
             socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            exercise_fixture(binary, bridge_path, server, name, listener)
    finally:
        SOCKET.unlink(missing_ok=True)
        server.shutdown()
        server.server_close()
        api_thread.join(timeout=5)
    print('isolated webhook observation, owner authorization and peer isolation passed')


if __name__ == '__main__':
    if len(sys.argv) not in (2, 3):
        raise SystemExit('usage: test-webhook-observe-http.py AGENT_BINARY [BRIDGE_PATH]')
    run(str(Path(sys.argv[1]).resolve()), Path(sys.argv[2]).resolve() if len(sys.argv) == 3 else
        ROOT / 'deploy/t4panel-webhook-observe-control.py')
