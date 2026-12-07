#!/usr/bin/env python3
"""Transfer and restore a synthetic full backup across isolated Docker zones."""
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parent.parent


def docker(*args, timeout=30, check=True):
    return subprocess.run(['docker', *map(str, args)], text=True, capture_output=True, timeout=timeout, check=check)


def credentials(root):
    spec = importlib.util.spec_from_file_location('tls_fixture', REPO / 'scripts/test-tls-fixture.py')
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    ca, source, target = (root / part for part in ('certs', 'source-credentials', 'target-credentials'))
    for path in (ca, source, target):
        path.mkdir(mode=0o700)
    _server, _client, pins = fixture.certificates(ca)
    for directory, role in ((source, 'client'), (target, 'server')):
        for name in ('ca.pem', role + '.pem', role + '.key'):
            shutil.copyfile(ca / name, directory / name)
            (directory / name).chmod(0o600)
        (directory / 'backup.key').write_bytes(b'k' * 32)
        (directory / 'backup.key').chmod(0o600)
    return source, target, pins


def mount(source, target):
    return f'type=bind,src={source},dst={target},readonly'


def base(network, credential_dir):
    return ['--network', network, '--read-only', '--tmpfs', '/tmp:rw,size=768m,mode=1777',
            '--tmpfs', '/run:rw,mode=755', '--tmpfs', '/t4panel:rw,mode=755',
            '--tmpfs', '/opt/t4panel:rw,mode=755', '--tmpfs', '/etc/t4panel:rw,mode=755',
            '--tmpfs', '/etc/t4panel-scheduler:rw,mode=755',
            '--tmpfs', '/var/lib/t4panel-lifecycle:rw,mode=755',
            '--tmpfs', '/usr/local/libexec/t4panel:rw,exec,mode=755',
            '--memory=1g', '--cpus=1', '--pids-limit=128', '--cap-drop', 'ALL',
            '--cap-add', 'SETUID', '--cap-add', 'SETGID', '--cap-add', 'KILL', '--cap-add', 'CHOWN',
            '--cap-add', 'DAC_OVERRIDE',
            '--security-opt', 'no-new-privileges', '-e', 'PYTHONDONTWRITEBYTECODE=1',
            '--mount', mount(REPO, '/t4'), '--mount', mount(credential_dir, '/credentials')]


def wait_ready(container):
    end = time.monotonic() + 90
    while time.monotonic() < end:
        result = docker('logs', container)
        logs = result.stdout + result.stderr
        if 'T4_BACKUP_TARGET_READY' in logs:
            return
        if docker('inspect', '--format', '{{.State.Running}}', container).stdout.strip() != 'true':
            raise RuntimeError('target stopped before listening: ' + logs)
        time.sleep(0.25)
    raise TimeoutError('target did not become ready')


def run():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root GitHub Actions runner')
    token = secrets.token_hex(6)
    network, target, source_name = 't4-backup-' + token, 't4-target-' + token, 't4-source-' + token
    image = 't4panel-backup-fixture:' + token
    with tempfile.TemporaryDirectory(prefix='t4-backup-zones-') as name:
        source_credentials, target_credentials, pins = credentials(Path(name))
        docker('build', '-f', REPO / 'scripts/test-backup-two-zone.Dockerfile', '-t', image,
               REPO / 'scripts', timeout=360)
        docker('network', 'create', '--internal', network)
        try:
            assert json.loads(docker('network', 'inspect', network).stdout)[0]['Internal'] is True
            docker('run', '-d', '--name', target, *base(network, target_credentials), image,
                   'python', '/t4/scripts/test-backup-zone-target.py', pins[1])
            wait_ready(target)
            addresses = json.loads(docker('inspect', target).stdout)[0]['NetworkSettings']['Networks']
            address = addresses[network]['IPAddress']
            source = docker('run', '--rm', '--name', source_name, *base(network, source_credentials), image,
                            'python', '/t4/scripts/test-backup-zone-source.py', address, pins[0], timeout=180)
            assert 'T4_BACKUP_SOURCE_VERIFIED' in source.stdout
            status = docker('wait', target, timeout=120).stdout.strip()
            output = docker('logs', target)
            if status != '0' or 'T4_BACKUP_TARGET_VERIFIED' not in output.stdout:
                raise RuntimeError('target restore failed: ' + output.stdout + output.stderr)
            print('two isolated zones restored Git, private files, MariaDB and synthetic PHP execution')
        finally:
            docker('rm', '-f', source_name, check=False)
            docker('rm', '-f', target, check=False)
            docker('network', 'rm', network, check=False)
            docker('image', 'rm', image, check=False, timeout=90)


if __name__ == '__main__':
    try:
        run()
    except subprocess.CalledProcessError as error:
        print('two-zone backup fixture failed: ' + (error.stderr or error.stdout), file=sys.stderr)
        raise
