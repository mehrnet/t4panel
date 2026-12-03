#!/usr/bin/env python3
"""Exercise the local webhook connector against a disposable loopback server."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
from threading import Thread

from t4panel_local_webhook import LocalWebhook, WebhookRateLimited, WebhookRejected, WebhookUnknown
import t4panel_webhook_observe as observe


BOT = '12345'
TOKEN = BOT + ':' + 'A' * 24


class Handler(BaseHTTPRequestHandler):
    def log_message(self, _format, *args):
        pass

    def do_POST(self):
        self.server.requests.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
        status, response = self.server.replies.pop(0)
        self.send_response(status)
        self.end_headers()
        self.wfile.write(response)


def encoded(data):
    return json.dumps(data).encode()


def expect_error(callback, error_type, secret=TOKEN):
    try:
        callback()
    except error_type as error:
        assert secret not in str(error)
        return
    raise AssertionError(f'expected {error_type.__name__}')


def exercise(client, server):
    server.replies.append((200, encoded({'ok': True, 'result': True})))
    client.delete()
    assert server.requests[-1] == (f'/bot{TOKEN}/deleteWebhook', {'drop_pending_updates': False})
    server.replies.append((200, encoded({'ok': True, 'result': True})))
    client.delete(drop_pending_updates=True)
    assert server.requests[-1][1]['drop_pending_updates'] is True
    server.replies.append((200, encoded({'ok': True, 'result': {'url': '', 'pending_update_count': 0}})))
    server.replies.append((200, encoded({'ok': True, 'result': True})))
    client.close()
    assert server.requests[-1] == (f'/bot{TOKEN}/close', {})
    server.replies.append((200, encoded({'ok': True, 'result': {'url': 'http://127.0.0.1:18080/webhook',
                                                               'pending_update_count': 0}})))
    expect_error(client.close, RuntimeError)
    assert server.requests[-1][0].endswith('/getWebhookInfo')
    server.replies.append((200, encoded({'ok': True, 'result': True})))
    client.set('http://127.0.0.1:18080/webhook', secret_token='fixture_secret',
               allowed_updates=['message', 'callback_query'])
    assert server.requests[-1] == (f'/bot{TOKEN}/setWebhook', {
        'url': 'http://127.0.0.1:18080/webhook', 'drop_pending_updates': False,
        'secret_token': 'fixture_secret', 'allowed_updates': ['message', 'callback_query']})
    server.replies.append((200, encoded({'ok': True, 'result': {'url': '', 'pending_update_count': 3}})))
    assert client.info() == {'url': '', 'pending_update_count': 3}
    assert server.requests[-1] == (f'/bot{TOKEN}/getWebhookInfo', {})
    server.replies.append((200, encoded({'ok': False, 'description': TOKEN})))
    expect_error(client.delete, WebhookRejected)
    before = len(server.requests)
    server.replies.append((429, encoded({'ok': False, 'error_code': 429, 'parameters': {'retry_after': 42}})))
    try:
        client.delete()
    except WebhookRateLimited as error:
        assert error.retry_after == 42 and TOKEN not in str(error)
    else:
        raise AssertionError('valid rate limit was not reported')
    assert len(server.requests) == before + 1
    server.replies.append((429, encoded({'ok': False, 'error_code': 429, 'parameters': {'retry_after': True}})))
    expect_error(client.delete, WebhookUnknown)
    before = len(server.requests)
    server.replies.append((500, encoded({'ok': True, 'result': True})))
    expect_error(client.delete, WebhookUnknown)
    assert len(server.requests) == before + 1, 'mutations must never be retried automatically'
    server.replies.append((200, b'x' * (64 * 1024 + 1)))
    expect_error(client.info, WebhookUnknown)
    server.replies.append((200, b'{"ok":true,"ok":true,"result":true}'))
    expect_error(client.delete, WebhookUnknown)
    server.replies.append((200, encoded({'ok': True, 'result': {'url': '', 'pending_update_count': True}})))
    expect_error(client.info, WebhookUnknown)
    before_invalid = len(server.requests)
    for target in ('https://example.com/hook', 'http://127.0.0.1:8080@evil.test/hook',
                   'http://localhost:8080/hook', 'http://127.0.0.1/hook'):
        expect_error(lambda: client.set(target), ValueError)
    expect_error(lambda: client.delete(drop_pending_updates=1), ValueError)
    expect_error(lambda: client.set('http://127.0.0.1:8080/hook', allowed_updates=['message', 'message']), ValueError)
    assert len(server.requests) == before_invalid


def observe_config(server):
    with tempfile.TemporaryDirectory(prefix='webhook-observe-') as name:
        root = Path(name)
        state = root / 'state'
        state.mkdir(mode=0o755)
        path = root / (BOT + '.json')
        target = 'http://127.0.0.1:18080/webhook'
        path.write_text(json.dumps({'schema': 1, 'botId': BOT, 'token': TOKEN, 'target': target,
                                    'apiHost': '127.0.0.1', 'apiPort': server.server_port}))
        path.chmod(0o600)
        for url, expected in ((target, 'matching'), ('', 'absent'), ('http://127.0.0.1:1/token', 'other')):
            server.replies.append((200, encoded({'ok': True, 'result': {'url': url, 'pending_update_count': 3}})))
            result = observe.observe(BOT, root=root, state_root=state, owner=os.geteuid())
            assert result == {'botId': BOT, 'urlState': expected, 'pendingUpdates': 3}
            if url:
                assert url not in json.dumps(result)
        server.replies.append((200, encoded({'ok': True, 'result': {'url': '\ud800', 'pending_update_count': 0}})))
        expect_error(lambda: observe.observe(BOT, root=root, state_root=state, owner=os.geteuid()), WebhookUnknown)
        before = len(server.requests)
        expect_error(lambda: observe.observe('99999', root=root, state_root=state, owner=os.geteuid()), OSError)
        assert len(server.requests) == before
        marker = state / (BOT + '.migration-intent')
        marker.touch()
        expect_error(lambda: observe.observe(BOT, root=root, state_root=state, owner=os.geteuid()), RuntimeError)
        assert len(server.requests) == before


def run():
    expect_error(lambda: LocalWebhook('99999', TOKEN), ValueError)
    expect_error(lambda: LocalWebhook(BOT, TOKEN, host='example.com'), ValueError)
    expect_error(lambda: LocalWebhook(BOT, TOKEN, host='192.0.2.1'), ValueError)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.requests, server.replies = [], []
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = LocalWebhook(BOT, TOKEN, port=server.server_port)
        exercise(client, server)
        observe_config(server)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    expect_error(client.delete, WebhookUnknown)


if __name__ == '__main__':
    run()
    print('isolated local webhook connector checks passed')
