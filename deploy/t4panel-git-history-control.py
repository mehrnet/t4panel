#!/usr/bin/python3
"""Root socket bridge for bounded bot-scoped Git history reads."""
import json
import pwd
import socket
import struct
import sys

from t4panel_git_history import history
from t4panel_git_changes import changes
from t4panel_git_preview import preview
from t4panel_webhook_config import unique_fields


def serve(sock):
    _, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != pwd.getpwnam('t4panel-agent').pw_uid:
        raise ValueError('unauthorized peer')
    sock.settimeout(10)
    with sock.makefile('rb') as stream:
        line, trailing = stream.readline(9501), stream.read(1)
    if len(line) > 9500 or not line.endswith(b'\n') or trailing:
        raise ValueError('invalid request size')
    request = json.loads(line, object_pairs_hook=unique_fields)
    if not isinstance(request, dict):
        raise ValueError('invalid Git request')
    if set(request) == {'botId', 'cursor'}:
        result = history(request['botId'], request['cursor'])
    elif set(request) == {'botId', 'action'} and request['action'] == 'changes':
        result = changes(request['botId'])
    elif set(request) == {'botId', 'action', 'commit', 'path'} and request['action'] == 'preview':
        result = preview(request['botId'], request['commit'], request['path'])
    else:
        raise ValueError('invalid Git request')
    response = json.dumps({'ok': True, 'data': result}, ensure_ascii=False, separators=(',', ':')).encode() + b'\n'
    if len(response) > 131072:
        raise ValueError('Git history response exceeds limit')
    sock.sendall(response)


if __name__ == '__main__':
    connection = socket.socket(fileno=0)
    try:
        serve(connection)
    except Exception as error:
        print(f't4panel Git history request failed ({type(error).__name__})', file=sys.stderr)
        try:
            connection.sendall(b'{"ok":false,"error":"git_history_unavailable"}\n')
        except OSError:
            pass
