#!/usr/bin/env python3
"""Rehearse two exact CI artifacts under an isolated systemd instance."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import test_agent_upgrade_files as upgrade_files

BOT, PEER = '8863203143', '8973044179'
ZONE, KEY, TOKEN = 'upgrade-fixture', bytes(range(32)), 'ab' * 32
UNIT = f't4panel-upgrade-fixture-{os.getpid()}.service'
UNIT_PATH = Path('/etc/systemd/system') / UNIT
PEER_UNIT = f't4panel-upgrade-fixture-{os.getpid()}-peer.service'
PEER_PATH = Path('/etc/systemd/system') / PEER_UNIT
STATE = f't4panel-upgrade-fixture-{os.getpid()}'
STATE_ROOT = Path('/var/lib') / STATE
USER = f't4up{os.getpid()}'


def command(*args):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=30).stdout.strip()


def digest(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@contextmanager
def isolated_identity():
    try:
        pwd.getpwnam(USER)
    except KeyError:
        pass
    else:
        raise RuntimeError('refusing to reuse an existing fixture user')
    command('useradd', '--system', '--no-create-home', '--user-group', USER)
    try:
        yield
    finally:
        subprocess.run(['userdel', USER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def session(bot):
    expiry = int(time.time()) + 600
    claims = f'zone:{bot}:{ZONE}:{expiry}:{expiry}'
    return claims + '.' + hmac.new(KEY, claims.encode(), hashlib.sha256).hexdigest()


def call(base, method, path, token=None, body=None, etag=None):
    headers = {}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    if etag:
        headers['If-Match'] = etag
    payload = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        payload = json.dumps(body).encode()
    try:
        with urlopen(Request(base + path, data=payload, headers=headers, method=method), timeout=3) as response:
            return response.status, response.read(), response.headers
    except HTTPError as error:
        return error.code, error.read(), error.headers


def configure(root):
    snapshots, trees = root / 'snapshots', root / 'trees'
    snapshots.mkdir(); trees.mkdir(); (trees / BOT).mkdir()
    (trees / BOT / 'fixture.txt').write_text('isolated fixture\n')
    STATE_ROOT.mkdir(mode=0o755)
    journal = STATE_ROOT / 'journal'
    journal.mkdir(mode=0o700)
    marker = journal / '.initialized'
    marker.write_bytes(b't4panel-write-journal-v1\n')
    marker.chmod(0o600)
    identity = pwd.getpwnam(USER)
    os.chown(journal, identity.pw_uid, identity.pw_gid)
    os.chown(marker, identity.pw_uid, identity.pw_gid)
    upgrade_files.prepare(trees, BOT, identity)
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
    settings = {'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': TOKEN,
                'T4PANEL_AGENT_ZONE': ZONE, 'T4PANEL_AGENT_GRANT_KEY': KEY.hex(),
                'T4PANEL_AGENT_FILE_ROOT': str(snapshots), 'T4PANEL_AGENT_WORKTREE_PARENT': str(trees),
                'T4PANEL_AGENT_WORKTREES': json.dumps({BOT: str(trees / BOT)}, separators=(',', ':')),
                'T4PANEL_AGENT_DATABASES': json.dumps({BOT: [str(root / 'missing.sock'), 'fixture', 'fixture', 'fixture']}, separators=(',', ':')),
                'T4PANEL_AGENT_DATABASE_EDIT_BOT': BOT, 'T4PANEL_AGENT_WRITE_JOURNAL': str(journal)}
    env = root / 'agent.env'
    env.write_text(''.join(f"{key}='{value}'\n" for key, value in settings.items()))
    env.chmod(0o600)
    unit = Path('/src/deploy/t4panel-agent.service').read_text()
    replacements = {
        'User=t4panel-agent': f'User={USER}', 'Group=t4panel-agent': f'Group={USER}',
        '/etc/t4panel-agent/agent.env': str(env),
        '/opt/t4panel-agent/current/t4panel-agent': str(root / 'current' / 't4panel-agent'),
        '/var/lib/t4panel-agent/router-policies': str(STATE_ROOT / 'policies'),
        '/var/lib/t4panel-router/applied.json': str(root / 'absent-router-status.json'),
        'StateDirectory=t4panel-agent/router-policies': f'StateDirectory={STATE}/policies {STATE}/journal',
    }
    for old, new in replacements.items():
        if unit.count(old) != 1:
            raise RuntimeError(f'unexpected service template: {old}')
        unit = unit.replace(old, new)
    if unit.count('\n[Install]') != 1:
        raise RuntimeError('unexpected service template section')
    unit = unit.replace('\n[Install]', f'\nReadWritePaths={trees}\n\n[Install]')
    UNIT_PATH.write_text(unit)
    UNIT_PATH.chmod(0o644)
    return f'http://127.0.0.1:{port}'


def switch(root, release):
    command('systemctl', 'stop', UNIT)
    temporary = root / 'next'
    temporary.symlink_to(release, target_is_directory=True)
    os.replace(temporary, root / 'current')
    command('systemctl', 'start', UNIT)


def ready(base, expected):
    for _ in range(100):
        try:
            status, _, _ = call(base, 'GET', '/v1/capabilities', TOKEN)
            if status == 200:
                break
        except URLError:
            pass
        time.sleep(.1)
    else:
        raise RuntimeError('agent did not become ready')
    pid = command('systemctl', 'show', UNIT, '--property=MainPID', '--value')
    assert pid.isdecimal() and int(pid) > 1
    assert digest(f'/proc/{pid}/exe') == digest(expected / 't4panel-agent')
    status = Path(f'/proc/{pid}/status').read_text()
    assert f'Uid:\t{pwd.getpwnam(USER).pw_uid}\t' in status
    assert call(base, 'GET', '/v1/capabilities')[0] == 401
    assert call(base, 'GET', f'/v1/read-access/{PEER}/files', session(BOT))[0] == 401
    status, body, _ = call(base, 'GET', f'/v1/files/{BOT}/fixture.txt', session(BOT))
    assert status == 200 and json.loads(body)['text'] == 'isolated fixture\n'


def policy(base, *, save=False):
    path, token = f'/v1/router/{BOT}/policy', session(BOT)
    status, body, headers = call(base, 'GET', path, token)
    assert status == 200
    if save:
        status, body, _ = call(base, 'PUT', path, token, {'blocked_paths': ['/private']}, headers['ETag'])
        assert status == 200
    return json.loads(body)['blocked_paths']


def capabilities(base, expected_import):
    status, body, _ = call(base, 'GET', f'/v1/database/{BOT}/writes', session(BOT))
    assert status == 200
    data = json.loads(body)
    assert data['botId'] == BOT and data['available'] is True
    assert ('importAvailable' in data) == expected_import
    assert call(base, 'GET', f'/v1/database/{BOT}/writes', session(PEER))[0] == 401


def journal(base, *, create=False):
    token, operation = session(BOT), 'a' * 32
    path = f'/v1/database/{BOT}/writes'
    request = {'operationId': operation, 'sql': "UPDATE items SET value='fixture'", 'confirmWrite': True}
    if create:
        assert call(base, 'POST', path, token, request)[0] == 202
        for _ in range(100):
            code, body, _ = call(base, 'GET', f'{path}/{operation}', token)
            if code == 200 and json.loads(body)['status'] == 'indeterminate':
                break
            time.sleep(.1)
        else:
            raise RuntimeError('fixture operation did not settle')
    code, body, _ = call(base, 'GET', f'{path}/{operation}', token)
    assert code == 200 and json.loads(body)['status'] == 'indeterminate'
    code, body, _ = call(base, 'POST', path, token, request)
    assert code == 202 and json.loads(body)['status'] == 'indeterminate'
    request['sql'] = 'DELETE FROM items'
    assert call(base, 'POST', path, token, request)[0] == 409
    assert call(base, 'GET', f'{path}/{operation}', session(PEER))[0] == 401


def run(baseline, candidate, baseline_revision, candidate_revision, baseline_import, candidate_import):
    if os.geteuid() != 0 or os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('container') != 'docker':
        raise RuntimeError('requires an isolated GitHub Actions systemd container')
    if any(os.path.lexists(path) for path in (UNIT_PATH, PEER_PATH, STATE_ROOT)):
        raise RuntimeError('refusing to overwrite an existing unit or state')
    for artifact, revision in ((baseline, baseline_revision), (candidate, candidate_revision)):
        info = json.loads(command(str(artifact), '--build-info'))
        assert info['revision'] == revision and info['target'] == 'x86_64-unknown-linux-musl'
    assert baseline_revision != candidate_revision and digest(baseline) != digest(candidate)
    with isolated_identity(), tempfile.TemporaryDirectory(prefix='t4panel-upgrade-', dir='/opt') as name:
        root = Path(name); root.chmod(0o755)
        releases = []
        for index, artifact in enumerate((baseline, candidate)):
            release = root / str(index); release.mkdir(mode=0o755)
            shutil.copyfile(artifact, release / 't4panel-agent'); (release / 't4panel-agent').chmod(0o755)
            releases.append(release)
        try:
            base = configure(root)
            PEER_PATH.write_text('[Service]\nType=simple\nExecStart=/bin/sleep infinity\n')
            command('systemctl', 'daemon-reload')
            command('systemctl', 'start', PEER_UNIT)
            peer_pid = command('systemctl', 'show', PEER_UNIT, '--property=MainPID', '--value')
            switch(root, releases[0]); ready(base, releases[0]); capabilities(base, baseline_import)
            upgrade_files.save(base, 'before', 'baseline', call, session, BOT, PEER)
            assert policy(base, save=True) == ['/private']
            journal(base, create=True)
            switch(root, releases[1]); ready(base, releases[1]); capabilities(base, candidate_import)
            upgrade_files.save(base, 'baseline', 'candidate', call, session, BOT, PEER)
            assert policy(base) == ['/private']
            journal(base)
            switch(root, releases[0]); ready(base, releases[0]); capabilities(base, baseline_import)
            upgrade_files.save(base, 'candidate', 'rollback', call, session, BOT, PEER)
            assert policy(base) == ['/private']
            journal(base)
            assert command('systemctl', 'show', PEER_UNIT, '--property=MainPID', '--value') == peer_pid
            command('systemctl', 'is-active', '--quiet', PEER_UNIT)
        except Exception:
            logs = subprocess.run(['journalctl', '-u', UNIT, '--no-pager', '-n', '60'],
                                  text=True, capture_output=True, timeout=15, check=False)
            sys.stderr.write(logs.stdout + logs.stderr)
            raise
        finally:
            subprocess.run(['systemctl', 'stop', UNIT, PEER_UNIT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            UNIT_PATH.unlink(missing_ok=True)
            PEER_PATH.unlink(missing_ok=True)
            subprocess.run(['systemctl', 'daemon-reload'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            shutil.rmtree(STATE_ROOT, ignore_errors=True)
    print('exact CI agent upgrade and rollback preserved state and bot authorization')


if __name__ == '__main__':
    if len(sys.argv) != 7 or any(value not in ('true', 'false') for value in sys.argv[5:]):
        raise SystemExit('usage: test-agent-upgrade-systemd.py BASELINE CANDIDATE BASELINE_REVISION CANDIDATE_REVISION BASELINE_IMPORT CANDIDATE_IMPORT')
    run(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5] == 'true', sys.argv[6] == 'true')
