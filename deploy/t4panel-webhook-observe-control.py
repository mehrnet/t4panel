#!/usr/bin/python3
"""Bounded, read-only bridge to one test bot's local webhook configuration."""
import json
import pwd
import socket
import struct
import sys

from t4panel_webhook_config import unique_fields
from t4panel_webhook_observe import observe


from t4panel_scheduler_roster import enrolled_bots
MAX_SAFE_INTEGER = 9007199254740991


def serve(sock, *, observer=observe):
    _, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != pwd.getpwnam('t4panel-agent').pw_uid:
        raise ValueError('unauthorized peer')
    sock.settimeout(2)
    with sock.makefile('rb') as source:
        line, trailing = source.readline(257), source.read(1)
    if len(line) > 256 or not line.endswith(b'\n') or trailing:
        raise ValueError('invalid request')
    request = json.loads(line, object_pairs_hook=unique_fields)
    if (not isinstance(request, dict) or set(request) != {'botId'}
            or request['botId'] not in enrolled_bots()):
        raise ValueError('invalid bot')
    bot = request['botId']
    data = observer(bot)
    if (not isinstance(data, dict) or set(data) != {'botId', 'urlState', 'pendingUpdates'}
            or data['botId'] != bot or data['urlState'] not in ('matching', 'other', 'absent')
            or type(data['pendingUpdates']) is not int or not 0 <= data['pendingUpdates'] <= MAX_SAFE_INTEGER):
        raise ValueError('invalid observation')
    sock.sendall((json.dumps({'ok': True, 'data': data}, separators=(',', ':')) + '\n').encode())


if __name__ == '__main__':
    connection = socket.socket(fileno=0)
    try:
        serve(connection)
    except Exception:
        print('t4panel webhook observation unavailable', file=sys.stderr)
        try:
            connection.sendall(b'{"ok":false,"error":"observation_unavailable"}\n')
        except OSError:
            pass
