#!/usr/bin/env python3
"""Rehearse a paired recovery set across two isolated container zones."""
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
    network, target, source = 't4-pair-' + token, 't4-pair-target-' + token, 't4-pair-source-' + token
    image = 't4panel-pair-fixture:' + token
    with tempfile.TemporaryDirectory(prefix='t4-pair-zones-') as name:
        source_credentials, target_credentials, pins = BASE.credentials(Path(name))
        BASE.docker('build', '-f', BASE.REPO / 'scripts/test-backup-two-zone.Dockerfile', '-t', image,
                    BASE.REPO / 'scripts', timeout=360)
        BASE.docker('network', 'create', '--internal', network)
        try:
            assert json.loads(BASE.docker('network', 'inspect', network).stdout)[0]['Internal'] is True
            BASE.docker('run', '-d', '--name', target, *BASE.base(network, target_credentials), image,
                        'python', '/t4/scripts/test-recovery-zone-target.py', pins[1])
            BASE.wait_ready(target)
            networks = json.loads(BASE.docker('inspect', target).stdout)[0]['NetworkSettings']['Networks']
            address = networks[network]['IPAddress']
            outcome = BASE.docker('run', '--rm', '--name', source, *BASE.base(network, source_credentials), image,
                                  'python', '/t4/scripts/test-recovery-zone-source.py', address, pins[0], timeout=180)
            assert 'T4_RECOVERY_SOURCE_VERIFIED' in outcome.stdout
            status = BASE.docker('wait', target, timeout=120).stdout.strip()
            logs = BASE.docker('logs', target)
            if status != '0' or 'T4_RECOVERY_TARGET_VERIFIED' not in logs.stdout:
                raise RuntimeError('paired target recovery failed: ' + logs.stdout + logs.stderr)
            print('two isolated zones recovered a paired database, Git tree and retained write outcomes')
        finally:
            BASE.docker('rm', '-f', source, check=False)
            BASE.docker('rm', '-f', target, check=False)
            BASE.docker('network', 'rm', network, check=False)
            BASE.docker('image', 'rm', image, check=False, timeout=90)


if __name__ == '__main__':
    try:
        run()
    except subprocess.CalledProcessError as error:
        print('two-zone recovery fixture failed: ' + (error.stderr or error.stdout), file=sys.stderr)
        raise
