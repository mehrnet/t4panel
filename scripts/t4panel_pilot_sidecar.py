#!/usr/bin/env python3
"""Read-only, temporary loopback verification for the approved Pizza pilot."""
import hashlib
import hmac
import http.client
import json
import os
import pwd
import resource
import secrets
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode

BOT = '8863203143'
PEER = '8973044179'
AGENT = 't8panel-agent.service'
UNITS = ('t4panel-8863203143-php.service', 't4panel-8863203143-webhook.service',
         't4panel-8863203143-cron.timer')


class PilotCheckError(Exception):
    pass


def unit(unit, prop):
    result = subprocess.run(['systemctl', 'show', unit, '--property=' + prop, '--value'],
                            capture_output=True, text=True, timeout=10, check=True)
    return result.stdout.strip()


def live_binding(pid):
    with open(f'/proc/{pid}/environ', 'rb') as source:
        raw = source.read().split(b'\x00')
    env = dict(item.split(b'=', 1) for item in raw if b'=' in item)
    if b'T4PANEL_AGENT_ACCESS_GATE_ROOT' in env or b'T4PANEL_AGENT_ACCESS_EPOCH_ROOT' in env:
        raise PilotCheckError('live access fences need separate handling')
    mapping = json.loads(env[b'T4PANEL_AGENT_DATABASES'])
    binding = mapping[BOT]
    if not isinstance(binding, list) or len(binding) != 4 or any(not isinstance(item, str) for item in binding):
        raise PilotCheckError('invalid test-bot binding')
    return binding


def drop(uid, gid):
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (15, 15))


def call(port, path, token=None):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=4)
    headers = {'Authorization': 'Bearer ' + token} if token else {}
    try:
        connection.request('GET', path, headers=headers)
        response = connection.getresponse()
        content = response.read(2 * 1024 * 1024)
        return response.status, content
    finally:
        connection.close()


def grant(bot, key):
    claims = f'v1:{bot}:pilot:database:{int(time.time()) + 25}'
    tag = hmac.new(key, claims.encode(), hashlib.sha256).hexdigest()
    return claims + '.' + tag


def session(bot, key):
    expiry = int(time.time()) + 25
    claims = f'zone:{bot}:pilot:{expiry}:{expiry}'
    return claims + '.' + hmac.new(key, claims.encode(), hashlib.sha256).hexdigest()


def inspect(port, token, key):
    checks = {}
    checks['anonymousDenied'] = call(port, '/v1/capabilities')[0] == 401
    checks['capabilities'] = call(port, '/v1/capabilities', token)[0] == 200
    path = f'/v1/database/{BOT}'
    checks['databaseAnonymousDenied'] = call(port, path)[0] == 401
    checks['peerGrantDenied'] = call(port, f'/v1/database/{PEER}', grant(BOT, key))[0] == 401
    checks['peerNotConfigured'] = call(port, f'/v1/database/{PEER}', grant(PEER, key))[0] == 404
    code, raw = call(port, path + '/writes', session(BOT, key))
    checks['trackedWritesDisabled'] = code == 200 and json.loads(raw).get('available') is False
    code, raw = call(port, path + '?limit=1&offset=0', grant(BOT, key))
    if code != 200:
        raise PilotCheckError(f'test database returned status {code}')
    first = json.loads(raw)
    if not isinstance(first.get('total'), int) or not isinstance(first.get('tables'), list):
        raise PilotCheckError('invalid database listing')
    checks['databaseRead'] = True
    checks['testDatabaseHasTables'] = first['total'] > 0
    if first['total'] == 0:
        return checks
    offset = 1 if first['total'] > 1 else 0
    code, raw = call(port, path + '?' + urlencode({'limit': 1, 'offset': offset}), grant(BOT, key))
    if code != 200:
        raise PilotCheckError('test database pagination failed')
    selected = json.loads(raw)['tables'][0]
    code, raw = call(port, path + '?' + urlencode({'limit': 2, 'q': selected}), grant(BOT, key))
    checks['databaseSearch'] = code == 200 and selected in json.loads(raw)['tables']
    code, raw = call(port, path + '?' + urlencode({'table': selected, 'schema': 1}), grant(BOT, key))
    schema = json.loads(raw) if code == 200 else {}
    checks['schemaMetadata'] = all(isinstance(schema.get(name), list) for name in ('schema', 'indexes', 'foreignKeys'))
    return checks


def candidate(binary, expected_hash, revision, user):
    if os.geteuid() != 0 or not binary.startswith('/tmp/t4-sidecar-') or not binary.endswith('/agent'):
        raise PilotCheckError('invalid scoped pilot invocation')
    parent = os.path.dirname(binary)
    directory = os.lstat(parent)
    if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid != 0 or directory.st_mode & 0o022
            or os.path.realpath(parent) != parent):
        raise PilotCheckError('unsafe candidate directory')
    fd = os.open(binary, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or info.st_mode & 0o022 or not 0 < info.st_size <= 128 * 1024 * 1024):
            raise PilotCheckError('unsafe candidate binary')
        with os.fdopen(fd, 'rb', closefd=False) as source:
            hasher = hashlib.sha256()
            while chunk := source.read(1024 * 1024):
                hasher.update(chunk)
            digest = hasher.hexdigest()
    finally:
        os.close(fd)
    if not hmac.compare_digest(digest, expected_hash):
        raise PilotCheckError('candidate digest mismatch')
    info = json.loads(subprocess.check_output([binary, '--build-info'], timeout=5,
                                              preexec_fn=lambda: drop(user.pw_uid, user.pw_gid)))
    if info.get('revision') != revision or info.get('target') != 'x86_64-unknown-linux-musl':
        raise PilotCheckError('candidate build identity mismatch')


def wait_ready(process, port, token):
    for _ in range(50):
        if process.poll() is not None:
            raise PilotCheckError('temporary agent exited')
        try:
            if call(port, '/v1/capabilities', token)[0] == 200:
                return
        except OSError:
            time.sleep(0.1)
    raise PilotCheckError('temporary agent did not become ready')


def run(binary, expected_hash, revision):
    if unit(AGENT, 'ActiveState') != 'active':
        raise PilotCheckError('existing agent is not active')
    original_pid = int(unit(AGENT, 'MainPID'))
    before = {name: unit(name, 'ActiveState') for name in UNITS}
    binding = live_binding(original_pid)
    user = pwd.getpwnam(unit(AGENT, 'User'))
    if user.pw_uid == 0:
        raise PilotCheckError('existing agent identity is privileged')
    candidate(binary, expected_hash, revision, user)
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
    token, key = secrets.token_hex(32), secrets.token_bytes(32)
    environment = {'PATH': '/usr/bin:/bin', 'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}',
                   'T4PANEL_AGENT_TOKEN': token, 'T4PANEL_AGENT_ZONE': 'pilot',
                   'T4PANEL_AGENT_GRANT_KEY': key.hex(),
                   'T4PANEL_AGENT_DATABASES': json.dumps({BOT: binding}, separators=(',', ':'))}
    log = tempfile.TemporaryFile()
    process = subprocess.Popen([binary, 'serve'], env=environment, stdin=subprocess.DEVNULL,
                               stdout=log, stderr=log, preexec_fn=lambda: drop(user.pw_uid, user.pw_gid))
    try:
        wait_ready(process, port, token)
        checks = inspect(port, token, key)
        checks['liveAgentUnchanged'] = (unit(AGENT, 'ActiveState') == 'active'
                                        and int(unit(AGENT, 'MainPID')) == original_pid)
        checks['testUnitsUnchanged'] = before == {name: unit(name, 'ActiveState') for name in UNITS}
        if not all(checks.values()):
            raise PilotCheckError('failed checks: ' + ','.join(name for name, result in checks.items() if not result))
        return checks
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        log.close()


def interrupted(_signum, _frame):
    raise SystemExit(1)


if __name__ == '__main__':
    signal.signal(signal.SIGHUP, interrupted)
    signal.signal(signal.SIGTERM, interrupted)
    try:
        if len(sys.argv) != 4:
            raise PilotCheckError('invalid pilot arguments')
        print(json.dumps({'botId': BOT, 'checks': run(*sys.argv[1:]), 'temporary': True}, separators=(',', ':')))
    except Exception as error:
        detail = str(error) if isinstance(error, PilotCheckError) else type(error).__name__
        print(json.dumps({'botId': BOT, 'ok': False, 'error': detail, 'temporary': True},
                         separators=(',', ':')), file=sys.stderr)
        raise SystemExit(1)
