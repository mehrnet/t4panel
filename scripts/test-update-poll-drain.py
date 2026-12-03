#!/usr/bin/env python3
"""Rehearse durable local polling with a synthetic Telegram Bot API."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Thread
from unittest.mock import patch

from t4panel_local_updates import LocalUpdates
from t4panel_local_webhook import WebhookUnknown
from t4panel_update_intake import set_paused
from t4panel_update_poll_drain import drain
from t4panel_update_store import UpdateStore
from t4panel_lifecycle import Manager

BOT = '8863203143'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path.endswith('/getWebhookInfo'):
            result = {'url': self.server.webhook, 'pending_update_count': len(self.server.updates)}
        elif self.path.endswith('/getUpdates'):
            assert payload['limit'] == 1 and payload['timeout'] == 0
            offset = payload.get('offset')
            if offset is not None and not self.server.ignore_offset:
                self.server.updates = [item for item in self.server.updates if item['update_id'] >= offset]
                if self.server.lose_response:
                    self.server.lose_response = False
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.connection.close()
                    return
            result = self.server.updates[:1]
        else:
            raise AssertionError('unexpected API method')
        data = json.dumps({'ok': True, 'result': result}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def rejects(callback, error):
    try:
        callback()
    except error:
        return
    raise AssertionError('unsafe update drain was accepted')


def crash_child(root, port):
    class Readiness:
        def enabled(self, _bot):
            return False
    class CrashUpdates(LocalUpdates):
        def next(self, offset=None):
            if offset is not None:
                os._exit(79)
            return super().next(offset)
    manager = Manager(Readiness(), state_root=root / 'state', runtime_root=root / 'runtime',
                      scheduler_lock_root=root / 'locks', root_uid=os.geteuid(),
                      group_for_bot=lambda _bot: os.getegid())
    store = UpdateStore(BOT, root / 'inbox', owner=os.geteuid())
    client = CrashUpdates(BOT, BOT + ':' + 'A' * 24, port=port)
    drain(store, manager, client)
    raise AssertionError('crash hook did not run')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-poll-drain-') as name:
        root = Path(name)
        manager, _routes, _runtime, _locks = FIXTURE.fixture(root)
        inbox = root / 'inbox'
        inbox.mkdir(mode=0o700)
        UpdateStore.provision(BOT, inbox, owner=os.geteuid())
        store = UpdateStore(BOT, inbox, owner=os.geteuid())
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.webhook, server.updates, server.lose_response, server.ignore_offset = '', [], False, False
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        client = LocalUpdates(BOT, BOT + ':' + 'A' * 24, port=server.server_port)
        try:
            rejects(lambda: drain(store, manager, client), RuntimeError)
            manager.stop(BOT, timeout=0)
            rejects(lambda: drain(store, manager, client), RuntimeError)
            set_paused(BOT, inbox, True, owner=os.geteuid())
            with patch('t4panel_update_poll_drain.monotonic', side_effect=[0, 31]):
                assert drain(store, manager, client)['observedEmpty'] is False
            server.webhook = 'http://127.0.0.1:8080/bot'
            rejects(lambda: drain(store, manager, client), RuntimeError)
            server.webhook = ''
            server.updates = [{'update_id': value} for value in (10, 11, 12)]
            assert drain(store, manager, client, max_updates=1)['observedEmpty'] is False
            assert drain(store, manager, client, max_updates=1)['observedEmpty'] is False
            assert drain(store, manager, client, max_updates=1)['observedEmpty'] is True
            assert not server.updates and store.stats()['total'] == 3
            server.updates = [{'update_id': 20}, {'update_id': 21}]
            server.lose_response = True
            rejects(lambda: drain(store, manager, client), WebhookUnknown)
            assert [item['update_id'] for item in server.updates] == [21]
            assert drain(store, manager, client)['observedEmpty'] is True
            assert store.stats()['total'] == 5
            server.updates = [{'update_id': 30}]
            with patch.object(store, 'enqueue', side_effect=OSError('injected disk failure')):
                rejects(lambda: drain(store, manager, client), OSError)
            assert [item['update_id'] for item in server.updates] == [30]
            assert drain(store, manager, client)['observedEmpty'] is True
            assert store.stats()['total'] == 6
            server.updates = [{'update_id': 40}]
            child = subprocess.run([sys.executable, __file__, '--crash-child', str(root), str(server.server_port)],
                                   timeout=15, check=False)
            assert child.returncode == 79
            assert [item['update_id'] for item in server.updates] == [40]
            assert store.stats()['total'] == 7
            assert drain(store, manager, client)['observedEmpty'] is True
            assert not server.updates and store.stats()['total'] == 7
            server.updates, server.ignore_offset = [{'update_id': 50}], True
            rejects(lambda: drain(store, manager, client), WebhookUnknown)
            assert [item['update_id'] for item in server.updates] == [50]
            server.ignore_offset = False
            assert drain(store, manager, client)['observedEmpty'] is True
            assert not server.updates and store.stats()['total'] == 8
        finally:
            server.shutdown()
            worker.join(timeout=5)
            server.server_close()
            store.close()
    print('local polling persists before offsets, survives response loss and retains failed updates')


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--crash-child':
        crash_child(Path(sys.argv[2]), int(sys.argv[3]))
    else:
        run()
