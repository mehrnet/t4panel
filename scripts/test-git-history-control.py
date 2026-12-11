#!/usr/bin/env python3
"""Exercise the fixed Unix bridge protocol and its peer credential check."""
import importlib.util
import json
import os
from pathlib import Path
import socket
from types import SimpleNamespace

path = Path(__file__).resolve().parents[1] / 'deploy/t4panel-git-history-control.py'
spec = importlib.util.spec_from_file_location('git_history_control', path)
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)
BOT = '8863203143'


def exchange(payload, uid):
    client, server = socket.socketpair()
    with client, server:
        client.sendall(payload)
        client.shutdown(socket.SHUT_WR)
        original = control.pwd.getpwnam
        control.pwd.getpwnam = lambda name: SimpleNamespace(pw_uid=uid)
        try:
            control.serve(server)
        finally:
            control.pwd.getpwnam = original
        return json.loads(client.recv(131072))


def rejected(payload, uid):
    try:
        exchange(payload, uid)
    except (ValueError, json.JSONDecodeError):
        return
    raise AssertionError('unsafe bridge request succeeded')


if __name__ == '__main__':
    calls = []
    control.history = lambda bot, cursor: calls.append((bot, cursor)) or {
        'botId': bot, 'state': 'no_head', 'commits': [], 'nextCursor': None, 'truncated': False}
    valid = json.dumps({'botId': BOT, 'cursor': None}).encode() + b'\n'
    result = exchange(valid, os.geteuid())
    assert result['ok'] and result['data']['state'] == 'no_head' and calls == [(BOT, None)]
    control.changes = lambda bot: {'botId': bot, 'state': 'ready', 'changes': [], 'truncated': False}
    status = json.dumps({'botId': BOT, 'action': 'changes'}).encode() + b'\n'
    assert exchange(status, os.geteuid())['data']['state'] == 'ready'
    control.preview = lambda bot, commit, path: {'botId': bot, 'commit': commit, 'path': path,
                                                 'state': 'ready', 'content': 'YQ=='}
    selection = {'botId': BOT, 'action': 'preview', 'commit': 'a' * 40, 'path': 'file.php'}
    payload = json.dumps(selection).encode() + b'\n'
    assert exchange(payload, os.geteuid())['data']['content'] == 'YQ=='
    rejected(payload, os.geteuid() + 1)
    rejected(json.dumps({**selection, 'extra': True}).encode() + b'\n', os.geteuid())
    rejected(valid, os.geteuid() + 1)
    rejected(b'{"botId":"1","botId":"2","cursor":null}\n', os.geteuid())
    rejected(b'{"botId":"1","cursor":null,"action":"execute"}\n', os.geteuid())
    rejected(b'{"botId":"1","cursor":null,"action":"changes"}\n', os.geteuid())
    rejected(b'x' * 9501 + b'\n', os.geteuid())
    rejected(valid + b'x', os.geteuid())
    assert len(calls) == 1
    print('Git history Unix peer, strict request and response checks passed')
