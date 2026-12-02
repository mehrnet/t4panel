#!/usr/bin/env python3
"""Exercise bot-scoped FastCGI POST framing and ambiguous delivery."""
import json
from functools import partial
import os
from pathlib import Path
import socket
import struct
import tempfile
from threading import Thread
import time

from t4panel_fastcgi import _record, _recv
from t4panel_update_fastcgi import DeliveryUnavailable, DeliveryUnknown, post as deliver

BOT = '8863203143'
post = partial(deliver, owner=os.geteuid())


def fake_fpm(listener, seen, respond):
    with listener.accept()[0] as connection:
        params, body = bytearray(), bytearray()
        while True:
            _version, kind, _request, size, padding, _ = struct.unpack('!BBHHBB', _recv(connection, 8))
            content = _recv(connection, size + padding)[:size]
            if kind == 4:
                params.extend(content)
            if kind == 5:
                if not content:
                    break
                body.extend(content)
        seen.append((bytes(params), bytes(body)))
        if respond == 'slow':
            time.sleep(0.5)
        elif respond:
            headers = f'Status: {respond} test\r\nContent-Type: text/plain\r\n\r\nOK'.encode()
            connection.sendall(_record(6, headers) + _record(6, b'') + _record(3, struct.pack('!IB3s', 0, 0, b'')))


def rejected(callback, exception):
    try:
        callback()
    except exception:
        return
    raise AssertionError('unsafe or incomplete FastCGI operation was accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-fcgi-') as name:
        root = Path(name)
        trees, sockets = root / 'trees', root / 'sockets'
        tree = trees / BOT
        tree.mkdir(parents=True)
        (tree / 'bot.php').write_text('<?php echo "OK";')
        endpoint = sockets / ('t4panel-' + BOT) / 'web.sock'
        endpoint.parent.mkdir(parents=True)
        outside = root / 'outside.php'
        outside.write_text('<?php echo "bad";')
        (tree / 'escape.php').symlink_to(outside)
        update = {'update_id': 9, 'message': {'text': 'x' * 70000}}
        for respond in (200, 503, None, 'slow'):
            seen = []
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(endpoint))
                listener.listen(1)
                thread = Thread(target=fake_fpm, args=(listener, seen, respond), daemon=True)
                thread.start()
                if isinstance(respond, int):
                    rejected(lambda: post(BOT, trees, sockets, 'bot.php', update,
                                          remote_addr='example.test'), ValueError)
                    rejected(lambda: post(BOT, trees, sockets, 'bot.php', update,
                                          query_params={'secret': 'x' * 5000}), ValueError)
                    assert post(BOT, trees, sockets, 'bot.php', update,
                                host='bot.example.test', secret_token='local-secret') == respond
                else:
                    rejected(lambda: post(BOT, trees, sockets, 'bot.php', update,
                                          timeout=0.1 if respond == 'slow' else 30), DeliveryUnknown)
                thread.join(timeout=5)
                assert not thread.is_alive() and len(seen) == 1
                assert b'REQUEST_METHOD' in seen[0][0] and b'POST' in seen[0][0]
                assert b'SCRIPT_FILENAME' in seen[0][0] and str(tree / 'bot.php').encode() in seen[0][0]
                if isinstance(respond, int):
                    assert b'HTTP_HOST' in seen[0][0] and b'bot.example.test' in seen[0][0]
                    assert b'HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN' in seen[0][0]
                assert json.loads(seen[0][1]) == update
            endpoint.unlink()
        rejected(lambda: post(BOT, trees, sockets, '../outside.php', update), ValueError)
        rejected(lambda: post(BOT, trees, sockets, 'escape.php', update), ValueError)
        rejected(lambda: post('12345', trees, sockets, 'bot.php', update), ValueError)
        rejected(lambda: post(BOT, trees, sockets, 'bot.php', update), DeliveryUnavailable)
        endpoint.parent.chmod(0o777)
        rejected(lambda: post(BOT, trees, sockets, 'bot.php', update), ValueError)
        endpoint.parent.chmod(0o755)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(endpoint))
        rejected(lambda: post(BOT, trees, sockets, 'bot.php', update), DeliveryUnavailable)
    print('bot-scoped FastCGI update framing and unknown-outcome checks passed')


if __name__ == '__main__':
    run()
