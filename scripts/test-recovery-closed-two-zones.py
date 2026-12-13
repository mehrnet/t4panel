#!/usr/bin/env python3
"""Rehearse closed recovery across two isolated, resource-limited zones."""
import importlib.util
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile


def module(filename):
    spec = importlib.util.spec_from_file_location('backup_zones', Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


BASE = module('test-backup-two-containers.py')


def run():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root GitHub Actions runner')
    token = secrets.token_hex(6)
    network, target, source = 't4-closed-' + token, 't4-closed-target-' + token, 't4-closed-source-' + token
    image = 't4panel-closed-fixture:' + token
    with tempfile.TemporaryDirectory(prefix='t4-closed-zones-') as name:
        source_credentials, target_credentials, pins = BASE.credentials(Path(name))
        reverse = Path(name) / 'reverse'
        reverse.mkdir(mode=0o700)
        reverse_client, reverse_server, reverse_pins = BASE.credentials(reverse)
        BASE.docker('build', '-f', BASE.REPO / 'scripts/test-backup-two-zone.Dockerfile', '-t', image,
                    BASE.REPO / 'scripts', timeout=360)
        BASE.docker('network', 'create', '--internal', network)
        try:
            assert json.loads(BASE.docker('network', 'inspect', network).stdout)[0]['Internal'] is True
            BASE.docker('run', '-d', '--name', target, *BASE.base(network, target_credentials), '--cap-add', 'FOWNER',
                        '--mount', BASE.mount(reverse_client, '/reverse'), image,
                        'python', '/t4/scripts/test-recovery-closed-zone-target.py', pins[1], source, reverse_pins[0])
            BASE.wait_ready(target)
            networks = json.loads(BASE.docker('inspect', target).stdout)[0]['NetworkSettings']['Networks']
            address = networks[network]['IPAddress']
            result = BASE.docker('run', '--rm', '--name', source, *BASE.base(network, source_credentials),
                                 '--cap-add', 'FOWNER', '--mount', BASE.mount(reverse_server, '/reverse'), image,
                                 'python', '/t4/scripts/test-recovery-closed-zone-source.py', address, pins[0], reverse_pins[1], timeout=240, check=False)
            if result.returncode:
                logs = BASE.docker('logs', target)
                raise RuntimeError(result.stderr + logs.stderr + logs.stdout)
            assert 'T4_CLOSED_SOURCE_VERIFIED' in result.stdout
            BASE.docker('exec', target, 'touch', '/run/return-verified')
            status = BASE.docker('wait', target, timeout=120).stdout.strip()
            logs = BASE.docker('logs', target)
            if status != '0' or 'T4_CLOSED_TARGET_VERIFIED' not in logs.stdout:
                raise RuntimeError('closed target recovery failed: ' + logs.stdout + logs.stderr)
            print('Forward handoff, interrupted dispatch, fresh reverse capture and resumed PHP webhook and cron passed')
        finally:
            BASE.docker('rm', '-f', source, check=False)
            BASE.docker('rm', '-f', target, check=False)
            BASE.docker('network', 'rm', network, check=False)
            BASE.docker('image', 'rm', image, check=False, timeout=90)


if __name__ == '__main__':
    try:
        run()
    except subprocess.CalledProcessError as error:
        print('two-zone closed recovery failed: ' + (error.stderr or error.stdout), file=sys.stderr)
        raise
