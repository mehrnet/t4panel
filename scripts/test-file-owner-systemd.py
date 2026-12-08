#!/usr/bin/env python3
"""Exercise the opt-in ownership capability in a disposable systemd sandbox."""
import errno
import importlib.util
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from urllib.error import URLError

import test_pilot_php_editor as editor
import test_file_staging_mounts as staging_mounts

SPEC = importlib.util.spec_from_file_location('tracked', Path(__file__).with_name('test-tracked-write-http.py'))
tracked = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tracked)
worktrees = tracked.worktrees
FIRST, PEER = tracked.FIRST, tracked.PEER


def command(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)


def verify_units():
    repo = Path(os.environ.get('T4PANEL_TEST_RUNTIME_ROOT', Path(__file__).resolve().parents[1]))
    service = (repo / 'deploy/t4panel-agent.service').read_text()
    dropin = (repo / 'deploy/t4panel-agent-file-owner.conf.example').read_text()
    for setting in ('NoNewPrivileges=yes', 'ProtectSystem=strict', 'ProtectHome=yes', 'PrivateTmp=yes'):
        assert setting in service.splitlines()
    settings = [line for line in dropin.splitlines() if line and not line.startswith(('#', '['))]
    assert settings == ['CapabilityBoundingSet=', 'CapabilityBoundingSet=CAP_CHOWN',
                        'AmbientCapabilities=', 'AmbientCapabilities=CAP_CHOWN',
                        'Environment=T4PANEL_AGENT_FILE_OWNER_CAPABILITY=1']
    staging = (repo / 'deploy/t4panel-agent-file-staging.conf.example').read_text()
    assert [line for line in staging.splitlines() if line and not line.startswith(('#', '['))] == [
        'ReadWritePaths=/t4panel']


def prepare(root):
    root.chmod(0o755)
    trees = root / 'trees'
    trees.mkdir(mode=0o755)
    trees.chmod(0o755)
    worktrees.ownership.make_stage(trees, 'nobody')
    for bot, value in ((FIRST, 'first'), (PEER, 'peer')):
        tree = trees / bot
        tree.mkdir(mode=0o755)
        path = tree / 'config.php'
        path.write_text(value)
        path.chmod(0o640)
        command('setfacl', '-m', 'u:nobody:rwx', str(tree))
        command('setfacl', '-m', 'u:nobody:rw,u:www-data:rw', str(path))
    source = trees / FIRST / 'source'
    (source / 'nested').mkdir(parents=True, mode=0o750)
    (source / 'nested/data').write_text('nested')
    for path in (source, source / 'nested'):
        path.chmod(0o750)
        command('setfacl', '-m', 'u:nobody:rx', str(path))
    command('setfacl', '-m', 'u:nobody:rwx', str(source))
    command('setfacl', '-m', 'u:nobody:r', str(source / 'nested/data'))
    readonly = trees / FIRST / 'readonly'
    readonly.mkdir(mode=0o750)
    readonly.chmod(0o750)
    command('setfacl', '-m', 'u:nobody:rx', str(readonly))
    (trees / FIRST / 'peer-link').symlink_to(trees / PEER / 'config.php')
    snapshot = root / 'snapshot'
    snapshot.mkdir(mode=0o755)
    snapshot.chmod(0o755)
    sentinel = root / 'outside-worktree'
    sentinel.write_text('protected')
    sentinel.chmod(0o644)
    return trees, snapshot, sentinel


def properties(trees, split=False, mixed=False):
    writable = (f'{trees / FIRST} {trees / PEER} {trees / ".t4panel-agent-staging"}'
                if split else f'{trees / FIRST} {trees}' if mixed else str(trees))
    return ['--property=User=nobody', '--property=Group=nogroup', '--property=Type=exec',
            '--property=NoNewPrivileges=yes', '--property=ProtectSystem=strict',
            '--property=ProtectHome=yes', '--property=PrivateTmp=yes',
            '--property=CapabilityBoundingSet=CAP_CHOWN', '--property=AmbientCapabilities=CAP_CHOWN',
            f'--property=ReadWritePaths={writable}']


def start(binary, root, trees, snapshot, unit, split=False, mixed=False):
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
    env = {'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': tracked.TOKEN,
           'T4PANEL_AGENT_ZONE': tracked.ZONE, 'T4PANEL_AGENT_GRANT_KEY': tracked.KEY.hex(),
           'T4PANEL_AGENT_FILE_ROOT': str(snapshot), 'T4PANEL_AGENT_WORKTREE_PARENT': str(trees),
           'T4PANEL_AGENT_DYNAMIC_WORKTREES': '1', 'T4PANEL_AGENT_FILE_OWNER_CAPABILITY': '1'}
    envfile = root / ('agent-split.env' if split else 'agent-mixed.env' if mixed else 'agent.env')
    descriptor = os.open(envfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        for key, value in env.items():
            stream.write(f'{key}={value}\n')
    args = ['systemd-run', f'--unit={unit}', '--collect', *properties(trees, split, mixed),
            f'--property=EnvironmentFile={envfile}', str(binary), 'serve']
    command(*args)
    base = f'http://127.0.0.1:{port}'
    for _ in range(100):
        try:
            status, _ = worktrees.call(base, 'GET', '/v1/capabilities', tracked.TOKEN)
            if status == 200:
                break
        except (URLError, OSError):
            pass
        time.sleep(.1)
    else:
        raise RuntimeError('confined agent did not become ready')
    pid = int(command('systemctl', 'show', unit, '--property=MainPID', '--value').stdout.strip())
    status = Path(f'/proc/{pid}/status').read_text()
    effective = next(line for line in status.splitlines() if line.startswith('CapEff:'))
    assert int(effective.split()[1], 16) == 1
    return base


def exercise(base, trees):
    first, peer = tracked.grant(FIRST), tracked.grant(PEER)
    path = trees / FIRST / 'config.php'
    os.setxattr(path, 'user.t4panel-test', b'\x00fixture\xff')
    before = editor.metadata(path)
    status, body = worktrees.call(base, 'PUT', f'/v1/files/{FIRST}/config.php', first,
                                  {'expected': 'first', 'text': 'changed'})
    worktrees.expect(status, 200, body)
    assert editor.metadata(path) == before and path.read_text() == 'changed'
    assert os.getxattr(path, 'user.t4panel-test') == b'\x00fixture\xff'
    status, body = worktrees.call(base, 'POST', f'/v1/files/{FIRST}', first,
                                  {'action': 'copy', 'path': 'config.php', 'destination': 'copied.php'})
    worktrees.expect(status, 200, body)
    copied = trees / FIRST / 'copied.php'
    assert editor.metadata(copied) == before and os.getxattr(copied, 'user.t4panel-test') == b'\x00fixture\xff'
    payload = {'action': 'copy_directory', 'path': 'source', 'destination': 'source-copy'}
    status, body = worktrees.call(base, 'POST', f'/v1/files/{FIRST}', first, payload)
    worktrees.expect(status, 200, body)
    for relative in ('', 'nested', 'nested/data'):
        source, copy = trees / FIRST / 'source' / relative, trees / FIRST / 'source-copy' / relative
        assert editor.metadata(source) == editor.metadata(copy)
    status, body = worktrees.call(base, 'POST', f'/v1/files/{FIRST}', first, payload)
    worktrees.expect(status, 409, body)
    assert not list((trees / '.t4panel-agent-staging').iterdir())
    status, body = worktrees.call(base, 'POST', f'/v1/files/{FIRST}', first,
                                  {'action': 'copy_directory', 'path': 'readonly', 'destination': 'blocked-copy'})
    worktrees.expect(status, 403, body)
    assert not (trees / FIRST / 'blocked-copy').exists()
    assert not list((trees / '.t4panel-agent-staging').iterdir())
    status, body = worktrees.call(base, 'PUT', f'/v1/files/{PEER}/config.php', first,
                                  {'expected': 'peer', 'text': 'wrong'})
    worktrees.expect(status, 401, body)
    status, _ = worktrees.call(base, 'PUT', f'/v1/files/{FIRST}/peer-link', first,
                               {'expected': 'peer', 'text': 'wrong'})
    assert status != 200 and (trees / PEER / 'config.php').read_text() == 'peer'
    status, body = worktrees.call(base, 'PUT', f'/v1/files/{PEER}/config.php', peer,
                                  {'expected': 'peer', 'text': 'peer-changed'})
    worktrees.expect(status, 200, body)
    assert (trees / PEER / 'config.php').stat().st_uid == 0


def prepare_php(trees, prefix, config):
    cli = prefix / 'php/8.5/usr/bin/php8.5'
    fpm = prefix / 'php/8.5/usr/sbin/php-fpm8.5'
    cli.parent.mkdir(parents=True)
    fpm.parent.mkdir(parents=True)
    for leaf in (cli.parent, fpm.parent):
        for directory in (leaf, *leaf.parents):
            if directory == prefix.parent:
                break
            directory.chmod(0o755)
    report = trees / FIRST / 'php-caps'
    cli.write_text(f"#!/bin/sh\n/usr/bin/awk '/^Cap(Eff|Amb):/ {{ print $2 }}' /proc/self/status > '{report}'\n"
                   "printf '8.5.13'\n")
    cli.chmod(0o755)
    fpm.write_text('#!/bin/sh\nexit 0\n')
    fpm.chmod(0o755)
    (config / 'php-version.env').write_text('T4PANEL_PHP_VERSION=8.5\n')
    return report


def verify_php_probe(base, report):
    import json
    status, body = worktrees.call(base, 'GET', f'/v1/php/{FIRST}', tracked.grant(FIRST))
    worktrees.expect(status, 200, body)
    data = json.loads(body)
    assert data['current'] == '8.5'
    assert {'version': '8.5', 'fullVersion': '8.5.13'} in data['installed']
    assert [int(value, 16) for value in report.read_text().splitlines()] == [0, 0]


def verify_sandbox(trees, sentinel, unit):
    code = ('import errno,os,sys\n'
            'try: os.chown(sys.argv[1], os.geteuid(), os.getegid())\n'
            'except OSError as error: sys.exit(0 if error.errno == int(sys.argv[2]) else 2)\n'
            'sys.exit(1)\n')
    command('systemd-run', f'--unit={unit}', '--collect', '--wait', '--pipe', *properties(trees),
            '/usr/bin/python3', '-c', code, str(sentinel), str(errno.EROFS))
    assert sentinel.stat().st_uid == 0 and sentinel.read_text() == 'protected'

def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 2:
        raise SystemExit('requires a disposable root CI runner and agent binary')
    verify_units()
    root = Path('/var/lib') / f't4panel-file-owner-ci-{os.getpid()}'
    prefix, config = Path('/opt/t4panel'), Path('/etc/t4panel-pizza-pilot')
    unit, probe = f't4panel-file-owner-ci-{os.getpid()}', f't4panel-file-owner-probe-{os.getpid()}'
    split = f't4panel-file-owner-split-{os.getpid()}'
    if any(os.path.lexists(path) for path in (root, prefix, config)):
        raise RuntimeError('fixture already exists')
    for candidate in (unit, probe, split):
        state = command('systemctl', 'show', candidate, '--property=LoadState', '--value').stdout.strip()
        if state != b'not-found':
            raise RuntimeError('fixture unit already exists')
    created = []
    try:
        for path in (root, prefix, config):
            path.mkdir(mode=0o755)
            created.append(path)
            path.chmod(0o755)
        trees, snapshot, sentinel = prepare(root)
        report = prepare_php(trees, prefix, config)
        binary = root / 't4panel-agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        base = start(binary, root, trees, snapshot, unit)
        exercise(base, trees)
        verify_php_probe(base, report)
        verify_sandbox(trees, sentinel, probe)
        split_base = start(binary, root, trees, snapshot, split, split=True)
        pid = int(command('systemctl', 'show', split, '--property=MainPID', '--value').stdout.strip())
        staging_mounts.verify(split_base, trees, pid, worktrees, tracked, FIRST)
        staging_mounts.verify_mixed(binary, root, trees, snapshot, start, command, worktrees, tracked, FIRST)
    except Exception:
        logs = subprocess.run(['journalctl', '-u', unit, '--no-pager', '-n', '60'],
                              text=True, capture_output=True, timeout=15, check=False)
        sys.stderr.write(logs.stdout + logs.stderr)
        raise
    finally:
        subprocess.run(['systemctl', 'stop', unit, probe, split], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=15)
        for path in reversed(created):
            shutil.rmtree(path)
    print('confined CAP_CHOWN saves preserve metadata; peer, host and PHP subprocess escalation denied')


if __name__ == '__main__':
    main()
