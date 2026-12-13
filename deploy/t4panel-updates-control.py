#!/usr/bin/python3
"""Root bridge for bot-scoped uncertain-update inspection and resolution."""
import json
import pwd
import re
import socket
import struct
import subprocess
import sys

from t4panel_update_status import STATES

from t4panel_scheduler_roster import enrolled_bots
ADMIN = '/usr/local/libexec/t4panel/t4panel_update_admin.py'
UPDATE_ID = re.compile(r'(?:0|[1-9][0-9]{0,18})\Z', re.ASCII)


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate control field')
        result[key] = value
    return result


def valid_id(value):
    return (isinstance(value, str) and UPDATE_ID.fullmatch(value) is not None
            and int(value) <= 9223372036854775807)


def valid_worker(worker):
    base = {'state', 'updatedAt'}
    timed = base | {'lastSuccessMs', 'lastSuccessAt'}
    if (not isinstance(worker, dict) or set(worker) not in (base, timed)
            or not isinstance(worker['state'], str) or worker['state'] not in STATES | {'unknown'}):
        return False
    updated = worker['updatedAt']
    if worker['state'] == 'unknown':
        return updated is None and set(worker) == base
    if type(updated) is not int or not 0 <= updated <= 8_640_000_000:
        return False
    if set(worker) == base:
        return True
    return (type(worker['lastSuccessMs']) is int and 0 <= worker['lastSuccessMs'] <= 3_600_000
            and type(worker['lastSuccessAt']) is int and 0 <= worker['lastSuccessAt'] <= updated)


def valid_status(data):
    inbox, worker = data.get('inbox'), data.get('worker')
    required = {'total', 'queued', 'leased', 'uncertain'}
    if (set(data) != {'botId', 'inbox', 'worker'} or not isinstance(inbox, dict)
            or not required <= set(inbox) or set(inbox) - required - {'unverifiedReceipts', 'legacyFallbacks'}
            or any(type(value) is not int or value < 0 for value in inbox.values())
            or inbox['total'] != inbox['queued'] + inbox['leased'] or inbox['uncertain'] > inbox['leased']
            or not valid_worker(worker)):
        return False
    return True


def valid_list(data):
    required = {'botId', 'uncertain', 'limitedTo'}
    if set(data) not in (required, required | {'unverifiedReceipts'}) or data.get('limitedTo') != 100:
        return False
    uncertain, unverified = data.get('uncertain'), data.get('unverifiedReceipts', [])
    if not isinstance(uncertain, list) or not isinstance(unverified, list) or len(uncertain) + len(unverified) > 100:
        return False
    ids = set()
    for items, timestamp in ((uncertain, 'startedAt'), (unverified, 'completedAt')):
        for item in items:
            allowed = {'updateId', timestamp}
            if (not isinstance(item, dict)
                    or (set(item) != allowed and not (timestamp == 'startedAt'
                        and set(item) == allowed | {'legacyRedelivery'} and item['legacyRedelivery'] is True))
                    or not valid_id(item['updateId']) or item['updateId'] in ids
                    or type(item[timestamp]) is not int or item[timestamp] < 0):
                return False
            ids.add(item['updateId'])
    return True


def serve(sock):
    _, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != pwd.getpwnam('t4panel-agent').pw_uid:
        raise ValueError('unauthorized peer')
    sock.settimeout(5)
    with sock.makefile('rb') as stream:
        line, trailing = stream.readline(257), stream.read(1)
    if len(line) > 256 or not line.endswith(b'\n') or trailing:
        raise ValueError('invalid request size')
    request = json.loads(line, object_pairs_hook=unique)
    if not isinstance(request, dict) or request.get('botId') not in enrolled_bots():
        raise ValueError('invalid bot')
    action, bot = request.get('action'), request['botId']
    if action in ('status', 'list') and set(request) == {'action', 'botId'}:
        args = []
    elif action in ('retry', 'acknowledge') and set(request) == {'action', 'botId', 'updateId'}:
        update_id = request['updateId']
        if not valid_id(update_id):
            raise ValueError('invalid update ID')
        args = ['--update-id', update_id]
    else:
        raise ValueError('invalid update control action')
    result = subprocess.run(['/usr/bin/python3', ADMIN, action, bot, *args],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LANG': 'C.UTF-8'}, timeout=30, check=False)
    if result.returncode or len(result.stdout) > 8192:
        sock.sendall(b'{"ok":false,"error":"update_control_failed"}\n')
        return
    data = json.loads(result.stdout, object_pairs_hook=unique)
    if not isinstance(data, dict) or data.get('botId') != bot:
        raise ValueError('invalid update control response')
    if action == 'status':
        if not valid_status(data):
            raise ValueError('invalid update status response')
    elif action == 'list':
        if not valid_list(data):
            raise ValueError('invalid update control response')
    else:
        if (set(data) != {'botId', 'decision', 'updateId'} or data.get('decision') != action
                or str(data.get('updateId')) != request['updateId']):
            raise ValueError('invalid update control response')
        data['updateId'] = request['updateId']
    sock.sendall((json.dumps({'ok': True, 'data': data}, separators=(',', ':')) + '\n').encode())


if __name__ == '__main__':
    connection = socket.socket(fileno=0)
    try:
        serve(connection)
    except Exception:
        print('t4panel update control request failed', file=sys.stderr)
        try:
            connection.sendall(b'{"ok":false,"error":"update_control_unavailable"}\n')
        except OSError:
            pass
