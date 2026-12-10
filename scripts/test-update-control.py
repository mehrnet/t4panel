#!/usr/bin/env python3
"""Exercise the local update-control bridge without running host services."""
import importlib.util
import json
import os
from pathlib import Path
import socket
from types import SimpleNamespace
from unittest.mock import patch

BOT = '8863203143'
SOURCE = Path(__file__).resolve().parents[1] / 'deploy/t4panel-updates-control.py'
SPEC = importlib.util.spec_from_file_location('bridge', SOURCE)
BRIDGE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BRIDGE)


def exchange(payload, response, *, uid=None):
    client, server = socket.socketpair()
    called = []
    def run(args, **_kwargs):
        called.append(args)
        return SimpleNamespace(returncode=0, stdout=json.dumps(response).encode())
    try:
        client.sendall(payload + b'\n')
        client.shutdown(socket.SHUT_WR)
        account = SimpleNamespace(pw_uid=os.getuid() if uid is None else uid)
        with patch.object(BRIDGE.pwd, 'getpwnam', return_value=account), patch.object(BRIDGE.subprocess, 'run', run):
            BRIDGE.serve(server)
        return json.loads(client.recv(8192)), called
    finally:
        client.close()
        server.close()


def rejected(callback):
    try:
        callback()
    except ValueError:
        return
    raise AssertionError('unsafe update control request was accepted')


def run():
    body = json.dumps({'action': 'list', 'botId': BOT}).encode()
    data = {'botId': BOT, 'uncertain': [{'updateId': '9223372036854775807', 'startedAt': 1}], 'limitedTo': 100}
    response, calls = exchange(body, data)
    assert response == {'ok': True, 'data': data} and calls[0][-2:] == ['list', BOT]
    status = {'botId': BOT, 'inbox': {'total': 1, 'queued': 0, 'leased': 1, 'uncertain': 1},
              'worker': {'state': 'blocked_uncertain', 'updatedAt': 1}}
    response, calls = exchange(json.dumps({'action': 'status', 'botId': BOT}).encode(), status)
    assert response == {'ok': True, 'data': status} and calls[0][-2:] == ['status', BOT]
    status['worker'].update(lastSuccessMs=17, lastSuccessAt=1)
    response, _calls = exchange(json.dumps({'action': 'status', 'botId': BOT}).encode(), status)
    assert response['data']['worker']['lastSuccessMs'] == 17
    status['worker']['lastSuccessAt'] = 2
    rejected(lambda: exchange(json.dumps({'action': 'status', 'botId': BOT}).encode(), status))
    status['worker']['lastSuccessAt'] = 1
    status['inbox']['unverifiedReceipts'] = 1
    response, _calls = exchange(json.dumps({'action': 'status', 'botId': BOT}).encode(), status)
    assert response['data']['inbox']['unverifiedReceipts'] == 1
    status['inbox']['legacyFallbacks'] = 1
    response, _calls = exchange(json.dumps({'action': 'status', 'botId': BOT}).encode(), status)
    assert response['data']['inbox']['legacyFallbacks'] == 1
    status['inbox']['legacyFallbacks'] = -1
    rejected(lambda: exchange(json.dumps({'action': 'status', 'botId': BOT}).encode(), status))
    status['inbox']['legacyFallbacks'] = 1
    status['inbox']['unverifiedReceipts'] = -1
    rejected(lambda: exchange(json.dumps({'action': 'status', 'botId': BOT}).encode(), status))
    extended = {'botId': BOT, 'uncertain': [{'updateId': '1', 'startedAt': 1}],
                'unverifiedReceipts': [{'updateId': '9223372036854775807', 'completedAt': 2}], 'limitedTo': 100}
    response, _calls = exchange(json.dumps({'action': 'list', 'botId': BOT}).encode(), extended)
    assert response['data']['unverifiedReceipts'][0]['updateId'] == '9223372036854775807'
    extended['uncertain'][0]['legacyRedelivery'] = True
    response, _calls = exchange(json.dumps({'action': 'list', 'botId': BOT}).encode(), extended)
    assert response['data']['uncertain'][0]['legacyRedelivery'] is True
    extended['uncertain'][0]['legacyRedelivery'] = False
    rejected(lambda: exchange(json.dumps({'action': 'list', 'botId': BOT}).encode(), extended))
    extended['uncertain'][0]['legacyRedelivery'] = True
    extended['unverifiedReceipts'][0]['updateId'] = '1'
    rejected(lambda: exchange(json.dumps({'action': 'list', 'botId': BOT}).encode(), extended))
    data = {'botId': BOT, 'decision': 'retry', 'updateId': 9223372036854775807}
    body = json.dumps({'action': 'retry', 'botId': BOT, 'updateId': '9223372036854775807'}).encode()
    response, calls = exchange(body, data)
    assert response['data']['updateId'] == '9223372036854775807'
    assert calls[0][-2:] == ['--update-id', '9223372036854775807']
    rejected(lambda: exchange(body, data, uid=os.getuid() + 1))
    rejected(lambda: exchange(b'{"action":"list","botId":"12345"}', data))
    rejected(lambda: exchange(b'{"action":"list","action":"list","botId":"8863203143"}', data))
    rejected(lambda: exchange(b'{"action":"retry","botId":"8863203143","updateId":"01"}', data))
    rejected(lambda: exchange(b'{"action":"retry","botId":"8863203143","updateId":"9223372036854775808"}', data))
    rejected(lambda: exchange(json.dumps({'action': 'list', 'botId': BOT}).encode(),
                              {'botId': BOT, 'uncertain': [{'updateId': 1, 'startedAt': 1}], 'limitedTo': 100}))
    print('update bridge peer identity, bot scope, exact IDs and strict response checks passed')


if __name__ == '__main__':
    run()
