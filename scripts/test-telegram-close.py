#!/usr/bin/env python3
"""Exercise durable local API closure against a synthetic loopback server."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Thread
from unittest.mock import patch

from t4panel_migration_fence import protect
from t4panel_local_updates import LocalUpdates
from t4panel_telegram_close import CloseDeferred, ClosePending, close_fenced
from t4panel_telegram_closed_capture import capture_closed
from t4panel_update_intake import set_paused
from t4panel_update_poll_drain import drain
from t4panel_update_store import UpdateStore
import t4panel_webhook_config as config
import t4panel_webhook_handoff as handoff
import t4panel_telegram_close_journal as close_journal

BOT, OPERATION = '8863203143', 'a' * 32
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        method = self.path.rsplit('/', 1)[-1]
        self.server.calls.append(method)
        if method == 'getWebhookInfo':
            status, body = 200, {'ok': True, 'result': {'url': '', 'pending_update_count': 0}}
        elif method == 'close':
            behavior = self.server.behaviors.pop(0)
            if behavior == 'lost':
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
                return
            if behavior == 'limited':
                status, body = 429, {'ok': False, 'error_code': 429, 'parameters': {'retry_after': 42}}
            elif behavior == 'rejected':
                status, body = 200, {'ok': False, 'error_code': 400}
            else:
                status, body = 200, {'ok': True, 'result': True}
        else:
            raise AssertionError('unexpected local API method')
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def rejects(callback, expected):
    try:
        callback()
    except expected as error:
        return error
    raise AssertionError('unsafe closure attempt was accepted')


def fixture(root, server):
    root.mkdir(mode=0o700)
    manager, _routes, _runtime, _locks = FIXTURE.fixture(root)
    inbox, settings = root / 'inbox', root / 'settings'
    inbox.mkdir(mode=0o700)
    settings.mkdir(mode=0o700)
    UpdateStore.provision(BOT, inbox, owner=os.geteuid())
    store = UpdateStore(BOT, inbox, owner=os.geteuid())
    document = {'schema': 1, 'botId': BOT, 'token': BOT + ':' + 'A' * 24,
                'target': 'http://127.0.0.1:8080/bot', 'apiHost': '127.0.0.1', 'apiPort': server.server_port}
    (settings / (BOT + '.json')).write_text(json.dumps(document))
    (settings / (BOT + '.json')).chmod(0o600)
    manager.stop(BOT, timeout=0)
    set_paused(BOT, inbox, True, owner=os.geteuid())
    protect(manager, BOT, 2, OPERATION)
    client, target, secret, updates = config.load(BOT, root=settings, owner=os.geteuid())
    prior = {'schema': 1, 'botId': BOT, 'action': 'withdraw', 'phase': 'confirmed',
             'operationId': 'b' * 32, 'configTag': handoff.config_tag(client, target, secret, updates)}
    journal = manager.state_root / ('webhook-' + BOT + '.json')
    journal.write_text(json.dumps(prior))
    journal.chmod(0o600)
    return manager, store, settings


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-telegram-close-') as name:
        root = Path(name)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.calls, server.behaviors = [], []
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            manager, store, settings = fixture(root / 'limited', server)
            try:
                now = [1000]
                close = lambda: close_fenced(store, manager, OPERATION, 2, config_root=settings, clock=lambda: now[0])
                source, archives = root / 'telegram-source', root / 'archives'
                source.mkdir(mode=0o700)
                archives.mkdir(mode=0o700)
                token = BOT + ':' + 'A' * 24
                state = source / token
                state.mkdir(mode=0o750)
                (state / 'td.binlog').write_bytes(b'synthetic closed state')
                (state / 'td.binlog').chmod(0o600)
                capture = lambda: capture_closed(store, manager, OPERATION, 2, b'k' * 32, source, archives,
                    service_uid=os.geteuid(), service_gid=os.getegid(), config_root=settings)
                rejects(capture, RuntimeError)
                server.behaviors = ['limited', 'success']
                assert rejects(close, CloseDeferred).retry_after == 42
                before = len(server.calls)
                assert rejects(close, CloseDeferred).retry_after == 42 and len(server.calls) == before
                now[0] += 42
                assert close()['phase'] == 'closed'
                before = len(server.calls)
                assert close()['phase'] == 'closed' and len(server.calls) == before
                poll = LocalUpdates(BOT, token, port=server.server_port)
                rejects(lambda: drain(store, manager, poll), RuntimeError)
                assert len(server.calls) == before
                receipt = capture()
                assert receipt['botId'] == BOT and token not in str(receipt) and len(server.calls) == before
                assert server.calls.count('close') == 2
            finally:
                store.close()
            manager, store, settings = fixture(root / 'lost', server)
            try:
                server.behaviors = ['lost']
                close = lambda: close_fenced(store, manager, OPERATION, 2, config_root=settings, clock=lambda: 1000)
                rejects(close, RuntimeError)
                before = len(server.calls)
                rejects(close, ClosePending)
                assert len(server.calls) == before
                rejects(lambda: capture_closed(store, manager, OPERATION, 2, b'k' * 32, source, archives,
                    service_uid=os.geteuid(), service_gid=os.getegid(), config_root=settings), RuntimeError)
            finally:
                store.close()
            manager, store, settings = fixture(root / 'rejected', server)
            try:
                server.behaviors = ['rejected']
                close = lambda: close_fenced(store, manager, OPERATION, 2, config_root=settings, clock=lambda: 1000)
                rejects(close, ClosePending)
                before = len(server.calls)
                rejects(close, ClosePending)
                assert len(server.calls) == before
            finally:
                store.close()
            manager, store, settings = fixture(root / 'lost-journal', server)
            try:
                server.behaviors = ['success']
                close = lambda: close_fenced(store, manager, OPERATION, 2, config_root=settings, clock=lambda: 1000)
                original_write = close_journal.write
                def interrupted_write(bot, journal_root, owner, record):
                    if record['phase'] == 'closed':
                        raise OSError('simulated closure journal sync failure')
                    return original_write(bot, journal_root, owner, record)
                with patch.object(close_journal, 'write', side_effect=interrupted_write):
                    rejects(close, OSError)
                before = len(server.calls)
                rejects(close, ClosePending)
                assert len(server.calls) == before
                rejects(lambda: capture_closed(store, manager, OPERATION, 2, b'k' * 32, source, archives,
                    service_uid=os.geteuid(), service_gid=os.getegid(), config_root=settings), RuntimeError)
            finally:
                store.close()
        finally:
            server.shutdown()
            worker.join(timeout=5)
            server.server_close()
    print('journaled local Bot API closure preserves rate limits and uncertain outcomes')


if __name__ == '__main__':
    run()
