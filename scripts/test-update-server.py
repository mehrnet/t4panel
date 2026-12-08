#!/usr/bin/env python3
"""Exercise the isolated loopback update server and its framing rules."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Thread
from unittest.mock import patch

from t4panel_update_server import Handler, Server, read_body
from t4panel_update_intake import lock as intake_lock, paused, set_paused
from t4panel_update_store import MAX_PAYLOAD, UpdateStore

BOT = '8863203143'
SECRET = 'local-secret'


def request(server, body, secret=SECRET):
    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
    try:
        connection.request('POST', '/' + BOT, body, {'X-Telegram-Bot-Api-Secret-Token': secret})
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def health(server, bot=BOT, secret=SECRET):
    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
    try:
        connection.request('GET', '/health/' + bot, headers={'X-Telegram-Bot-Api-Secret-Token': secret})
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def raw(server, headers):
    with socket.create_connection(('127.0.0.1', server.server_port), timeout=5) as connection:
        connection.sendall(('POST /' + BOT + ' HTTP/1.1\r\nHost: localhost\r\n' + headers + '\r\n').encode())
        return connection.recv(1024).split(b'\r\n', 1)[0]


def verify_paused_responses_release_lock(server, inbox):
    original = Handler.reply
    observed = []
    def reply(handler, status):
        if status == 503:
            with intake_lock(BOT, inbox, exclusive=True, owner=os.geteuid()):
                observed.append(handler.command)
        return original(handler, status)
    with patch.object(Handler, 'reply', reply):
        assert health(server) == 503
        assert request(server, b'{"update_id":43}') == 503
    assert observed == ['GET', 'POST']


def run():
    class Slow:
        connection = None
        rfile = None

        def __init__(self):
            self.connection = self.rfile = self

        def settimeout(self, _timeout):
            pass

        def read1(self, _limit):
            return b'x'

    ticks = iter((0, 1, 11))
    assert read_body(Slow(), 2, clock=lambda: next(ticks)) is None
    with tempfile.TemporaryDirectory(prefix='t4panel-update-server-') as name:
        root = Path(name)
        config, inbox = root / 'config', root / 'inbox'
        config.mkdir(mode=0o700)
        inbox.mkdir(mode=0o700)
        UpdateStore.provision(BOT, inbox, owner=os.geteuid())
        path = config / (BOT + '.json')
        path.write_text(json.dumps({'schema': 1, 'botId': BOT, 'token': BOT + ':' + 'A' * 24,
            'target': 'http://127.0.0.1:19000/' + BOT, 'apiHost': '127.0.0.1',
            'apiPort': 48081, 'secretToken': SECRET}))
        path.chmod(0o600)
        with Server(('127.0.0.1', 0), config, inbox, owner=os.geteuid(), bots={BOT}) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                assert health(server) == 204
                assert health(server, secret='wrong') == 403
                assert health(server, bot='8973044179') == 404
                assert request(server, b'{"update_id":42}', 'wrong') == 403
                assert request(server, b'{"update_id":42}') == 200
                assert request(server, b'{"update_id":42}') == 200
                with intake_lock(BOT, inbox, exclusive=False, owner=os.geteuid()):
                    try:
                        set_paused(BOT, inbox, True, owner=os.geteuid())
                    except BlockingIOError:
                        pass
                    else:
                        raise AssertionError('intake fence ignored an in-flight request')
                assert set_paused(BOT, inbox, True, owner=os.geteuid())
                assert not set_paused(BOT, inbox, True, owner=os.geteuid())
                assert paused(BOT, inbox, owner=os.geteuid())
                assert not paused('8973044179', inbox, owner=os.geteuid())
                verify_paused_responses_release_lock(server, inbox)
                assert set_paused(BOT, inbox, False, owner=os.geteuid())
                assert request(server, b'{"update_id":42}') == 200
                connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                try:
                    connection.request('POST', '/8973044179', b'{}',
                                       {'X-Telegram-Bot-Api-Secret-Token': SECRET})
                    response = connection.getresponse()
                    assert response.status == 404
                    response.read()
                finally:
                    connection.close()
                assert raw(server, 'Content-Length: 1\r\nContent-Length: 2\r\n').startswith(b'HTTP/1.1 400 ')
                assert raw(server, 'Content-Length: 1\r\nTransfer-Encoding: chunked\r\n').startswith(b'HTTP/1.1 400 ')
                assert raw(server, f'Content-Length: {MAX_PAYLOAD + 1}\r\n').startswith(b'HTTP/1.1 413 ')
                assert raw(server, 'Content-Length: 0\r\n').startswith(b'HTTP/1.1 403 ')
                assert raw(server, 'Content-Length: 500\r\n'
                           'X-Telegram-Bot-Api-Secret-Token: wrong\r\n').startswith(b'HTTP/1.1 403 ')
                assert raw(server, 'Content-Length: 0\r\nX-Telegram-Bot-Api-Secret-Token: a\r\n'
                           'X-Telegram-Bot-Api-Secret-Token: b\r\n').startswith(b'HTTP/1.1 403 ')
                acquired = 0
                try:
                    for _ in range(16):
                        assert server.slots.acquire(timeout=5)
                        acquired += 1
                    with socket.create_connection(('127.0.0.1', server.server_port), timeout=5) as conn:
                        try:
                            conn.sendall(b'GET / HTTP/1.1\r\nHost: localhost\r\n\r\n')
                            assert conn.recv(1024) == b''
                        except ConnectionResetError:
                            pass
                finally:
                    for _ in range(acquired):
                        server.slots.release()
            finally:
                server.shutdown()
                worker.join(timeout=5)
        store = UpdateStore(BOT, inbox, owner=os.geteuid())
        try:
            assert store.stats()['total'] == 1
        finally:
            store.close()
        with Server(('127.0.0.1', 0), config, inbox, owner=os.geteuid(), connection_deadline=0.2) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with socket.create_connection(('127.0.0.1', server.server_port), timeout=3) as conn:
                    conn.sendall(b'POST /8863203143 HTTP/1.1\r\nHost: local')
                    try:
                        assert conn.recv(1024) == b''
                    except ConnectionResetError:
                        pass
            finally:
                server.shutdown()
                worker.join(timeout=5)
        try:
            Server(('0.0.0.0', 0), config, inbox, owner=os.geteuid())
        except ValueError:
            pass
        else:
            raise AssertionError('non-loopback receiver was accepted')
    print('loopback receiver authentication, durable dedupe and HTTP framing passed')


if __name__ == '__main__':
    run()
