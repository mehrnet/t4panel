#!/usr/bin/env python3
"""Exercise the complete isolated update runtime using a synthetic executor."""
from http.client import HTTPConnection
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Event, Thread
import time

from t4panel_update_runtime import Runtime
from t4panel_update_health import check as check_health
from t4panel_update_intake import set_paused
from t4panel_update_status import observe
from t4panel_update_store import UpdateStore

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def request(port, bot, body):
    connection = HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        connection.request('POST', '/' + bot, body, {'X-Telegram-Bot-Api-Secret-Token': 'receiver-secret'})
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-update-runtime-') as name:
        root = Path(name)
        manager, _readiness, _runtime, _locks = FIXTURE.fixture(root)
        inbox, settings, webhook, status_root = (root / part for part in ('inbox', 'settings', 'webhook', 'status'))
        for directory in (inbox, settings, webhook, status_root):
            directory.mkdir(mode=0o700)
        UpdateStore.provision(BOT, inbox, owner=os.geteuid())
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        path = settings / (BOT + '.json')
        path.write_text(json.dumps({'schema': 1, 'botId': BOT, 'script': 'index.php', 'host': 'bot.example'}))
        path.chmod(0o600)
        path = webhook / (BOT + '.json')
        path.write_text(json.dumps({'schema': 1, 'botId': BOT, 'token': BOT + ':' + 'A' * 24,
            'target': f'http://127.0.0.1:{port}/{BOT}', 'apiHost': '127.0.0.1',
            'apiPort': 48081, 'secretToken': 'receiver-secret'}))
        path.chmod(0o600)
        seen, delivered, stop = [], Event(), Event()
        def deliver(bot, _trees, _sockets, _script, update, **_kwargs):
            seen.append((bot, update['update_id']))
            time.sleep(.02)
            delivered.set()
            return 200
        manager.start(BOT, timeout=0)
        runtime = Runtime([BOT], port, manager, settings=settings, webhooks=webhook, inbox=inbox,
                          trees='/unused', sockets='/unused', deliver=deliver, status_root=status_root)
        thread = Thread(target=runtime.run, args=(stop,), daemon=True)
        thread.start()
        try:
            body = b'{"update_id":42}'
            assert request(port, BOT, body) == 200
            assert request(port, PEER, body) == 404
            assert delivered.wait(10)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                store = UpdateStore(BOT, inbox, owner=os.geteuid())
                try:
                    done = store.stats()['total'] == 0
                finally:
                    store.close()
                if done:
                    break
                time.sleep(0.02)
            assert done and seen == [(BOT, 42)]
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                observation = observe(status_root, BOT, owner=os.geteuid())
                if 'lastSuccessMs' in observation:
                    break
                time.sleep(.05)
            assert observation['lastSuccessMs'] >= 20 and observation['lastSuccessAt'] > 0
            stored = json.loads((status_root / (BOT + '.json')).read_text())
            assert set(stored) == {'schema', 'botId', 'state', 'updatedAt', 'lastSuccessMs', 'lastSuccessAt'}
            assert request(port, BOT, body) == 200
            deadline = time.monotonic() + 10
            while True:
                try:
                    check_health(BOT, webhook_root=webhook, settings_root=settings,
                                 status_root=status_root, owner=os.geteuid())
                    break
                except RuntimeError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
            set_paused(BOT, inbox, True, owner=os.geteuid())
            try:
                check_health(BOT, webhook_root=webhook, settings_root=settings,
                             status_root=status_root, owner=os.geteuid())
            except RuntimeError:
                pass
            else:
                raise AssertionError('paused intake passed the readiness check')
        finally:
            stop.set()
            thread.join(timeout=10)
        assert not thread.is_alive()
        assert observe(status_root, BOT, owner=os.geteuid())['state'] == 'offline'
    print('isolated update runtime reception, dispatch, bot scope and shutdown passed')


if __name__ == '__main__':
    run()
