#!/usr/bin/env python3
"""Exercise authenticated update ingestion over a disposable loopback server."""
from http.client import HTTPConnection, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Thread
from unittest.mock import patch

import t4panel_update_ingress as ingress
from t4panel_update_store import MAX_PAYLOAD, UpdateStore

BOTS = ('8863203143', '8973044179')
SECRETS = ('first-secret', 'second-secret')


class Handler(BaseHTTPRequestHandler):
    def log_message(self, _format, *args):
        pass

    def do_POST(self):
        length = int(self.headers['Content-Length'])
        body = self.rfile.read(length)
        status = ingress.accept(self.path.lstrip('/'), self.headers.get('X-Telegram-Bot-Api-Secret-Token'),
                                body, config_root=self.server.config, inbox_root=self.server.inbox,
                                owner=os.geteuid())
        if status == 200 and self.server.disconnect_after_commit:
            self.server.disconnect_after_commit = False
            self.close_connection = True
            return
        self.send_response(status)
        self.send_header('Content-Length', '0')
        self.end_headers()


def request(server, bot, secret, body):
    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
    try:
        headers = {'X-Telegram-Bot-Api-Secret-Token': secret}
        connection.request('POST', '/' + bot, body, headers)
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def check_intake_timing(config, inbox):
    now = 1_800_000_000
    def accept(update):
        return ingress.accept(BOTS[0], SECRETS[0], json.dumps(update).encode(),
                              config_root=config, inbox_root=inbox, owner=os.geteuid())

    with patch.object(ingress.time, 'time', return_value=now), patch.object(ingress.LOG, 'warning') as log:
        delayed = {'update_id': 900, 'message': {'date': now - 301, 'text': 'private'}}
        assert accept(delayed) == accept(delayed) == 200
        assert accept({'update_id': 901, 'message': {'date': now - 1}}) == 200
        assert accept({'update_id': 902, 'callback_query': {'message': {'date': now - 9999}}}) == 200
        assert accept({'update_id': 903, 'edited_message': {'date': now - 9999}}) == 200
        assert accept({'update_id': 904, 'message': {'date': now + 5}}) == 200
        log.assert_called_once_with('Late Telegram message bot=%s update=%d age_at_intake_seconds=%d',
                                    BOTS[0], 900, 301)
        assert accept({'update_id': 905, 'channel_post': {'date': now - 30}}) == 200
        assert log.call_count == 2


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-ingress-') as name:
        root = Path(name)
        config, inbox = root / 'config', root / 'inbox'
        config.mkdir(mode=0o700)
        inbox.mkdir(mode=0o700)
        for bot in BOTS:
            UpdateStore.provision(bot, inbox, owner=os.geteuid())
        for bot, secret in zip(BOTS, SECRETS):
            path = config / (bot + '.json')
            path.write_text(json.dumps({'schema': 1, 'botId': bot, 'token': bot + ':' + 'A' * 24,
                'target': 'http://127.0.0.1:19000/webhook', 'apiHost': '127.0.0.1',
                'apiPort': 48081, 'secretToken': secret}))
            path.chmod(0o600)
        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            server.config, server.inbox = config, inbox
            server.disconnect_after_commit = False
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                body = b'{"update_id":17,"message":{"text":"example"}}'
                assert request(server, BOTS[0], SECRETS[1], body) == 403
                assert request(server, '99999', SECRETS[0], body) == 404
                assert request(server, BOTS[0], SECRETS[0], b'{"update_id":1,"update_id":2}') == 400
                assert request(server, BOTS[0], SECRETS[0], b'x' * (MAX_PAYLOAD + 1)) == 413
                with patch('t4panel_update_store.os.fsync', side_effect=OSError('sync failed')):
                    assert request(server, BOTS[0], SECRETS[0], body) == 503
                with patch.object(ingress.UpdateStore, 'enqueue', side_effect=sqlite3.OperationalError('disk full')):
                    assert request(server, BOTS[0], SECRETS[0], body) == 503
                server.disconnect_after_commit = True
                try:
                    request(server, BOTS[0], SECRETS[0], body)
                except RemoteDisconnected:
                    pass
                else:
                    raise AssertionError('the simulated lost response was received')
                assert request(server, BOTS[0], SECRETS[0], body) == 200
                assert request(server, BOTS[0], SECRETS[0], body) == 200
                assert request(server, BOTS[0], SECRETS[0], b'{"update_id":17}') == 503
                assert request(server, BOTS[1], SECRETS[1], body) == 200
            finally:
                server.shutdown()
                worker.join(timeout=5)
        for bot in BOTS:
            store = UpdateStore(bot, inbox, owner=os.geteuid())
            try:
                lease, rows = store.claim()
                assert [item[0] for item in rows] == [17]
                store.ack(lease, [17])
            finally:
                store.close()
        assert ingress.accept(BOTS[0], SECRETS[0], body, config_root=config, inbox_root=inbox,
                              owner=os.geteuid()) == 200
        store = UpdateStore(BOTS[0], inbox, owner=os.geteuid())
        try:
            assert store.stats()['total'] == 0
        finally:
            store.close()
        check_intake_timing(config, inbox)
    print('isolated authenticated ingress, commit-before-ack, failure and retry checks passed')


if __name__ == '__main__':
    run()
