#!/usr/bin/env python3
"""Disposable systemd and agent setup for bot-scoped recovery rehearsals."""
from contextlib import contextmanager
import grp
import importlib.util
import json
import os
from pathlib import Path
import pwd
import socket
import subprocess
import time


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


TRACKED = module('tracked_fixture', 'test-tracked-write-http.py')
WRITES = module('journal_fixture', 'test-write-journal-transfer.py')
PROVISION = module('mutation_provision', 'provision-mutation-fence.py')
UNIT = 't4panel-agent.service'
UNIT_PATH = Path('/etc/systemd/system') / UNIT


def command(*args, check=True):
    return subprocess.run(['systemctl', *args], check=check, capture_output=True, text=True, timeout=15)


def fences(root):
    group = grp.getgrgid(pwd.getpwnam('nobody').pw_gid).gr_name
    for bot in (TRACKED.FIRST, TRACKED.PEER):
        PROVISION.provision(bot, root=root, group=group, sealed=True)


def configure(root, socket_path, access_roots=False, session_root=None, database_registry=None, worktrees=None):
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
    env = {'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': TRACKED.TOKEN,
           'T4PANEL_AGENT_ZONE': TRACKED.ZONE, 'T4PANEL_AGENT_GRANT_KEY': TRACKED.KEY.hex(),
           'T4PANEL_AGENT_WRITE_JOURNAL': str(root / 'journal'),
           'T4PANEL_AGENT_MUTATION_FENCE_ROOT': str(root / 'fences'), 'T4PANEL_AGENT_MUTATION_FENCE_SEALS': '1',
           'T4PANEL_AGENT_DATABASES': json.dumps({
               TRACKED.FIRST: [str(socket_path), 'fence_test', 'fence', 'fixture'],
               TRACKED.PEER: [str(socket_path), 'peer_test', 'peer', 'fixture']}, separators=(',', ':')),
           'T4PANEL_AGENT_DATABASE_EDIT_BOTS': json.dumps([TRACKED.FIRST, TRACKED.PEER], separators=(',', ':'))}
    if database_registry is not None:
        del env['T4PANEL_AGENT_DATABASES'], env['T4PANEL_AGENT_DATABASE_EDIT_BOTS']
        env['T4PANEL_AGENT_DATABASE_REGISTRY'] = str(database_registry)
    if access_roots:
        env.update({'T4PANEL_AGENT_ACCESS_GATE_ROOT': str(root / 'gate'),
                    'T4PANEL_AGENT_ACCESS_EPOCH_ROOT': str(root / 'epochs')})
    if session_root is not None:
        env['T4PANEL_AGENT_REVOCATION_ROOT'] = str(session_root)
    if worktrees is not None:
        env.update({'T4PANEL_AGENT_FILE_ROOT': str(worktrees), 'T4PANEL_AGENT_WORKTREE_PARENT': str(worktrees),
                    'T4PANEL_AGENT_DYNAMIC_WORKTREES': '1'})
    path = root / 'agent.env'
    path.write_text(''.join(f"{key}='{value}'\n" for key, value in env.items()))
    path.chmod(0o600)
    return port, path


def wait_ready(port):
    base = f'http://127.0.0.1:{port}'
    for _ in range(100):
        try:
            code, _body = TRACKED.worktrees.call(base, 'GET', '/v1/capabilities', TRACKED.TOKEN)
            if code == 200:
                return base
        except OSError:
            pass
        time.sleep(0.1)
    raise TimeoutError('synthetic agent did not become ready')


@contextmanager
def agent(root, binary, socket_path, access_roots=False, session_root=None, database_registry=None, worktrees=None,
          prestart=None, service_extra=''):
    existing = command('show', UNIT, '--property=LoadState', '--value', check=False)
    if os.path.lexists(UNIT_PATH) or (existing.returncode == 0 and existing.stdout.strip() != 'not-found'):
        raise RuntimeError('refusing to replace an existing agent service')
    port, env = configure(root, socket_path, access_roots, session_root, database_registry, worktrees)
    guard = '' if prestart is None else f'ExecStartPre=+{prestart}\n'
    UNIT_PATH.write_text(f'[Unit]\nDescription=Disposable test agent\n[Service]\nUser=nobody\n'
                         f'EnvironmentFile={env}\n{service_extra}{guard}ExecStart={binary} serve\n')
    UNIT_PATH.chmod(0o644)
    try:
        command('daemon-reload')
        command('start', UNIT)
        base = wait_ready(port)
        pid = int(command('show', UNIT, '--property=MainPID', '--value').stdout.strip())
        yield base, pid
    finally:
        command('stop', UNIT, check=False)
        UNIT_PATH.unlink(missing_ok=True)
        command('daemon-reload', check=False)
        command('reset-failed', UNIT, check=False)
