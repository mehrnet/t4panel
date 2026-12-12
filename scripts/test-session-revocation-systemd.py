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


def unit_arguments(binary, unit, root, port, enabled, pin=None):
    options = ['systemd-run', '--quiet', '--unit=' + unit, '--service-type=exec',
               '-p', 'User=nobody', '-p', 'Group=nogroup', '-p', 'ProtectSystem=strict',
               '-p', 'ProtectHome=yes', '-p', 'PrivateTmp=yes', '-p', 'NoNewPrivileges=yes',
               '-p', 'StateDirectory=' + str(root.relative_to('/var/lib')), '-p', 'StateDirectoryMode=0700']
    environment = {'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': 'a' * 64,
                   'T4PANEL_AGENT_ZONE': 'pizza', 'T4PANEL_AGENT_GRANT_KEY': FIXTURE.KEY.hex()}
    if enabled:
        environment['T4PANEL_AGENT_REVOCATION_ROOT'] = str(root)
    for key, value in environment.items():
        options += ['--setenv=' + key + '=' + value]
    if pin is not None:
        options += ['-p', 'ExecStartPre=/usr/bin/sha256sum --status --strict --check ' + str(pin)]
    return [*options, binary, 'serve']


def start(binary, unit, root, port, enabled, pin=None):
    command(unit_arguments(binary, unit, root, port, enabled, pin))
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


def run(binary, baseline):
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('disposable GitHub Actions runner required')
    name = 't4panel-session-fixture-' + secrets.token_hex(8)
    parent = Path('/var/lib') / (name + '-parent')
    root = parent / 'session-revocations'
    sibling = parent / 'router-policies'
    seals = Path('/var/lib') / (name + '-seals')
    installed = Path('/usr/local/bin') / name
    installed_baseline = Path('/usr/local/bin') / (name + '-baseline')
    current = Path('/usr/local/bin') / (name + '-current')
    pin = Path('/var/lib') / (name + '.sha256')
    account = pwd.getpwnam('nobody')
    parent.mkdir(mode=0o750)
    os.chown(parent, 0, account.pw_gid)
    sibling.mkdir(mode=0o700)
    os.chown(sibling, account.pw_uid, account.pw_gid)
    root.mkdir(mode=0o700)
    seals.mkdir(mode=0o700)
    units = [name + '-legacy', name + '-active', name + '-downgrade', name + '-restart']
    try:
        with open(binary, 'rb') as source, open(installed, 'xb') as destination:
            shutil.copyfileobj(source, destination)
        installed.chmod(0o755)
        with open(baseline, 'rb') as source, open(installed_baseline, 'xb') as destination:
            shutil.copyfileobj(source, destination)
        installed_baseline.chmod(0o755)
        current.symlink_to(installed_baseline)
        with installed.open('rb') as binary_file:
            digest = hashlib.file_digest(binary_file, 'sha256').hexdigest()
        with pin.open('x') as pin_file:
            pin_file.write(f'{digest}  {current}\n')
        pin.chmod(0o644)
        os.chown(root, account.pw_uid, account.pw_gid)
        for bot in (FIRST, PEER):
            PROVISION.provision(root, bot, account.pw_uid, account.pw_gid, seals=seals)
        denied = command(['/usr/sbin/runuser', '-u', 'nobody', '--', '/usr/bin/test', '-r',
                          str(seals / (FIRST + '.seal'))], check=False)
        assert denied.returncode != 0, 'agent identity can read root-owned enrollment seal'
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        start(str(current), units[0], root, port, False)
        first, peer = session(port, FIRST), session(port, PEER)
        assert FIXTURE.request(port, 'POST', '/v1/session/revoke', first)[0] in (404, 501)
        command(['systemctl', 'stop', units[0]])
        current.unlink()
        current.symlink_to(installed)
        start(str(current), units[1], root, port, True, pin)
        assert (parent.stat().st_uid, parent.stat().st_gid, parent.stat().st_mode & 0o777) == (0, account.pw_gid, 0o750)
        assert (sibling.stat().st_uid, sibling.stat().st_gid, sibling.stat().st_mode & 0o777) == (
            account.pw_uid, account.pw_gid, 0o700)
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 200
        assert FIXTURE.request(port, 'POST', '/v1/session/revoke', first)[0] == 200
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 401
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 200
        command(['systemctl', 'stop', units[1]])
        current.unlink()
        current.symlink_to(installed_baseline if binary != baseline else '/usr/bin/true')
        assert command(['/usr/bin/sha256sum', '--status', '--strict', '--check', str(pin)], check=False).returncode != 0
        result = command(unit_arguments(str(current), units[2], root, port, True, pin), check=False)
        if result.returncode == 0:
            assert command(['systemctl', 'is-active', '--quiet', units[2]], check=False).returncode != 0
        current.unlink()
        current.symlink_to(installed)
        start(str(current), units[3], root, port, True, pin)
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', first)[0] == 401
        assert FIXTURE.request(port, 'POST', '/v1/session/refresh', peer)[0] == 200
        print('systemd opt-in preserved sessions, blocked an unpinned downgrade, and retained revocation')
    finally:
        for unit in units:
            command(['systemctl', 'stop', unit], check=False)
        shutil.rmtree(parent)
        shutil.rmtree(seals)
        current.unlink(missing_ok=True)
        pin.unlink(missing_ok=True)
        installed.unlink(missing_ok=True)
        installed_baseline.unlink(missing_ok=True)


if __name__ == '__main__':
    if len(sys.argv) not in (2, 3):
        raise SystemExit('usage: test-session-revocation-systemd.py AGENT_BINARY [BASELINE_BINARY]')
    candidate = str(Path(sys.argv[1]).resolve())
    run(candidate, str(Path(sys.argv[2]).resolve()) if len(sys.argv) == 3 else candidate)
