#!/usr/bin/env python3
"""Exercise the packaged observation socket in a disposable systemd container."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
from threading import Thread
import time

SOURCE = Path(__file__).resolve().parents[1]
LIB = Path('/usr/local/libexec/t4panel')
CONFIG = Path('/etc/t4panel-webhooks')
STATE = Path('/var/lib/t4panel-lifecycle')
UNIT = Path('/etc/systemd/system')
SOCKET = Path('/run/t4panel-webhook-observe.sock')
BOT = '8863203143'
TARGET = 'http://127.0.0.1:18080/private-fixture'


class LocalAPI(BaseHTTPRequestHandler):
    def log_message(self, _format, *args):
        pass

    def do_POST(self):
        self.server.calls.append(self.path.split('/')[-1])
        content = json.dumps({'ok': True, 'result': {'url': self.server.url,
                             'pending_update_count': 4}}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def command(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stdout.strip()


def query(user):
    code = """import json,socket
s=socket.socket(socket.AF_UNIX); s.settimeout(15); s.connect('/run/t4panel-webhook-observe.sock')
s.sendall((json.dumps({'botId':'8863203143'})+'\\n').encode()); s.shutdown(socket.SHUT_WR)
f=s.makefile('rb'); print(f.readline().decode())
"""
    args = ['/usr/bin/python3', '-c', code]
    if user:
        args = ['runuser', '-u', user, '--', *args]
    return subprocess.run(args, capture_output=True, text=True, timeout=20)


def ensure_clean():
    for path in (LIB, CONFIG, STATE, SOCKET, UNIT / 't4panel-webhook-observe.socket',
                 UNIT / 't4panel-webhook-observe@.service'):
        if os.path.lexists(path):
            raise RuntimeError(f'refusing to overwrite {path}')


def setup(server):
    LIB.mkdir(parents=True)
    CONFIG.mkdir(mode=0o700)
    STATE.mkdir(mode=0o755)
    for path in (SOURCE / 'scripts').glob('*.py'):
        shutil.copyfile(path, LIB / path.name)
    executable = LIB / 't4panel-webhook-observe-control.py'
    shutil.copyfile(SOURCE / 'deploy' / executable.name, executable)
    executable.chmod(0o755)
    for name in ('t4panel-webhook-observe.socket', 't4panel-webhook-observe@.service'):
        shutil.copyfile(SOURCE / 'deploy' / name, UNIT / name)
    path = CONFIG / (BOT + '.json')
    path.write_text(json.dumps({'schema': 1, 'botId': BOT, 'token': BOT + ':' + 'A' * 24,
        'target': TARGET, 'apiHost': '127.0.0.1', 'apiPort': server.server_port}))
    path.chmod(0o600)
    command('systemctl', 'daemon-reload')
    command('systemctl', 'start', 't4panel-webhook-observe.socket')


def verify_timeout():
    module = LIB / 't4panel_webhook_observe.py'
    original = module.read_text()
    unit = UNIT / 't4panel-webhook-observe@.service'
    content = unit.read_text()
    assert 'RuntimeMaxSec=8' in content
    unit.write_text(content.replace('RuntimeMaxSec=8', 'RuntimeMaxSec=3'))
    module.write_text('import time\ndef observe(bot):\n    time.sleep(60)\n')
    command('systemctl', 'daemon-reload')
    started = time.monotonic()
    result = query('t4panel-agent')
    assert 2 <= time.monotonic() - started < 12
    assert not result.stdout.strip()
    module.write_text(original)
    unit.write_text(content)
    command('systemctl', 'daemon-reload')
    assert json.loads(query('t4panel-agent').stdout)['ok']


def cleanup():
    subprocess.run(['systemctl', 'stop', 't4panel-webhook-observe.socket'],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for name in ('t4panel-webhook-observe.socket', 't4panel-webhook-observe@.service'):
        (UNIT / name).unlink(missing_ok=True)
    subprocess.run(['systemctl', 'daemon-reload'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for path in (LIB, CONFIG, STATE):
        shutil.rmtree(path, ignore_errors=True)
    SOCKET.unlink(missing_ok=True)


def run():
    if os.geteuid() != 0 or os.environ.get('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated GitHub Actions systemd container')
    ensure_clean()
    server = ThreadingHTTPServer(('127.0.0.1', 0), LocalAPI)
    server.url, server.calls = TARGET, []
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        setup(server)
        result = json.loads(query('t4panel-agent').stdout)
        assert result == {'ok': True, 'data': {'botId': BOT, 'urlState': 'matching', 'pendingUpdates': 4}}
        assert TARGET not in json.dumps(result)
        assert json.loads(query(None).stdout) == {'ok': False, 'error': 'observation_unavailable'}
        assert query('t4b8973044179').returncode != 0
        (STATE / (BOT + '.migration-intent')).touch()
        before = len(server.calls)
        assert json.loads(query('t4panel-agent').stdout) == {'ok': False, 'error': 'observation_unavailable'}
        assert len(server.calls) == before
        (STATE / (BOT + '.migration-intent')).unlink()
        verify_timeout()
        assert all(method == 'getWebhookInfo' for method in server.calls)
        print('systemd observer activation, protected peer and service timeout passed')
    except Exception:
        subprocess.run(['journalctl', '-u', 't4panel-webhook-observe@*', '-n', '60', '--no-pager'], check=False)
        raise
    finally:
        cleanup()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


if __name__ == '__main__':
    run()
