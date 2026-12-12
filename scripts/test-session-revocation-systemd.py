#!/usr/bin/env python3
"""Rehearse opt-in session revocation under a disposable shared systemd agent."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import secrets
import shutil
import socket
import subprocess
import sys
import time


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIXTURE = load('access_gate_http_fixture', 'test-access-gate-http.py')
PROVISION = load('provision_session_revocation', 'provision-session-revocation.py')
FIRST, PEER = FIXTURE.BOTS


def command(args, *, check=True):
    return subprocess.run(args, check=check, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)


def start(binary, unit, root, port, enabled):
    options = ['systemd-run', '--quiet', '--unit=' + unit, '--service-type=exec',
               '-p', 'User=nobody', '-p', 'Group=nogroup', '-p', 'ProtectSystem=strict',
               '-p', 'ProtectHome=yes', '-p', 'PrivateTmp=yes', '-p', 'NoNewPrivileges=yes',
               '-p', 'StateDirectory=' + root.name, '-p', 'StateDirectoryMode=0700']
    environment = {'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': 'a' * 64,
                   'T4PANEL_AGENT_ZONE': 'pizza', 'T4PANEL_AGENT_GRANT_KEY': FIXTURE.KEY.hex()}
    if enabled:
        environment['T4PANEL_AGENT_REVOCATION_ROOT'] = str(root)
    for key, value in environment.items():
        options += ['--setenv=' + key + '=' + value]
    command([*options, binary, 'serve'])
    for _ in range(150):
        try:
            FIXTURE.request(port, 'GET', f'/v1/read-access/{FIRST}/files', 'invalid')
            pid = int(command(['systemctl', 'show', '-p', 'MainPID', '--value', unit]).stdout)
            with open(f'/proc/{pid}/exe', 'rb') as current, open(binary, 'rb') as expected:
                if hashlib.file_digest(current, 'sha256').digest() != hashlib.file_digest(expected, 'sha256').digest():
                    raise RuntimeError('unexpected agent executable')
            return
        except OSError:
            time.sleep(.05)
    raise RuntimeError('disposable systemd agent did not start')


def session(port, bot):
    now = int(time.time())
    grant = FIXTURE.token(f'exchange:{bot}:pizza:{now + 30}:{now + 28800}')
    status, body = FIXTURE.request(port, 'POST', '/v1/session/refresh', grant)
    assert status == 200
    return json.loads(body)['accessToken']


def run(binary):
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('disposable GitHub Actions runner required')
    name = 't4panel-session-fixture-' + secrets.token_hex(8)
    root = Path('/var/lib') / name
    seals = Path('/var/lib') / (name + '-seals')
    installed = Path('/usr/local/bin') / name
    account = pwd.getpwnam('nobody')
    root.mkdir(mode=0o700)
    seals.mkdir(mode=0o700)
    units = [name + '-legacy', name + '-active', name + '-restart']
    try:
        with open(binary, 'rb') as source, open(installed, 'xb') as destination:
            shutil.copyfileobj(source, destination)
        installed.chmod(0o755)
        os.chown(root, account.pw_uid, account.pw_gid)
        for bot in (FIRST, PEER):
            PROVISION.provision(root, bot, account.pw_uid, account.pw_gid, seals=seals)
        denied = command(['/usr/sbin/runuser', '-u', 'nobody', '--', '/usr/bin/test', '-r',
                          str(seals / (FIRST + '.seal'))], check=False)
        assert denied.returncode != 0, 'agent identity can read root-owned enrollment seal'
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        start(str(installed), units[0], root, port, False)
        first, peer = session(port, FIRST), session(port, PEER)
        assert FIXTURE.request(port, 'POST', '/v1/session/revoke', first)[0] == 501
        command(['systemctl', 'stop', units[0]])
        start(str(installed), units[1], root, port, True)
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 200
        assert FIXTURE.request(port, 'POST', '/v1/session/revoke', first)[0] == 200
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 401
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 200
        command(['systemctl', 'stop', units[1]])
        start(str(installed), units[2], root, port, True)
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 401
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 200
        print('systemd opt-in preserved existing sessions and retained bot revocation across restart')
    finally:
        for unit in units:
            command(['systemctl', 'stop', unit], check=False)
        shutil.rmtree(root)
        shutil.rmtree(seals)
        installed.unlink(missing_ok=True)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: test-session-revocation-systemd.py AGENT_BINARY')
    run(str(Path(sys.argv[1]).resolve()))
