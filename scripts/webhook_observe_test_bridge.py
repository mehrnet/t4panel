"""Synthetic bridge transport for isolated webhook observer rehearsals."""
import importlib.util
import json
import os
import socket
from threading import Thread
from types import SimpleNamespace

BOT = '8863203143'
OTHER = 'http://127.0.0.1:18081/private-token'


def connection_handler(connection, bridge, observer):
    with connection:
        try:
            bridge.serve(connection, observer=observer)
        except Exception:
            try:
                connection.sendall(b'{"ok":false,"error":"observation_unavailable"}\n')
            except OSError:
                pass


def bridge_loop(listener, stop, bridge, observer):
    listener.settimeout(.2)
    while not stop.is_set():
        try:
            connection, _ = listener.accept()
        except TimeoutError:
            continue
        Thread(target=connection_handler, args=(connection, bridge, observer), daemon=True).start()


def bridge_fixture(path):
    spec = importlib.util.spec_from_file_location('observer_bridge', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.pwd.getpwnam = lambda _name: SimpleNamespace(pw_uid=os.geteuid())
    return module


def raw_bridge(bridge, payload, observer):
    client, server = socket.socketpair()
    with client, server:
        worker = Thread(target=connection_handler, args=(server, bridge, observer))
        worker.start()
        client.sendall(payload)
        client.shutdown(socket.SHUT_WR)
        result = client.recv(1024)
        worker.join(timeout=3)
        assert not worker.is_alive()
        return json.loads(result)


def validate_bridge(bridge):
    calls = []
    def observe_bad(bot):
        calls.append(bot)
        return {'botId': bot, 'urlState': 'matching', 'pendingUpdates': 1, 'url': OTHER}
    for payload in (b'{"botId":"12345"}\n', b'{"botId":"8863203143","action":"set"}\n',
                    b'{"botId":"8863203143","botId":"8973044179"}\n',
                    b'{"botId":"8863203143"}\nextra'):
        assert raw_bridge(bridge, payload, observe_bad) == {'ok': False, 'error': 'observation_unavailable'}
    assert not calls
    result = raw_bridge(bridge, b'{"botId":"8863203143"}\n', observe_bad)
    assert result == {'ok': False, 'error': 'observation_unavailable'} and calls == [BOT]
    assert OTHER not in json.dumps(result)
