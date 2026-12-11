#!/usr/bin/env python3
"""Launch test-bot backup verification in a constrained, disposable container."""
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time

import t4panel_backup_auth as auth
import t4panel_backup_capacity as capacity
import t4panel_stopped_backup_set as backup_set
from t4panel_lifecycle import checked_bot
from t4panel_telegram_install_paths import private_root

DOCKER = ['/usr/bin/docker', '--host', 'unix:///var/run/docker.sock']
ENV = {'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent'}
IMAGE = re.compile(r'sha256:[0-9a-f]{64}\Z', re.ASCII)
CONTAINER = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
TIMEOUT = 600
OUTPUT_LIMIT = 64 * 1024


def docker(args, *, check=True):
    return subprocess.run(DOCKER + args, env=ENV, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=30, check=check)


def paths(bot, operation, source, key, scratch):
    checked_bot(bot)
    if not isinstance(operation, str) or not backup_set.OPERATION.fullmatch(operation):
        raise ValueError('invalid backup operation')
    source = private_root(Path(source), 0)
    scratch = private_root(Path(scratch), 0)
    key = Path(key)
    if (source.name != bot + '-' + operation or not key.is_absolute()
            or os.path.realpath(key) != str(key) or source == scratch
            or source in scratch.parents or scratch in source.parents
            or source in key.parents or scratch in key.parents):
        raise ValueError('unsafe isolated verification paths')
    for path in (source, key, scratch):
        if any(ord(char) < 32 or char == ',' for char in str(path)):
            raise ValueError('unsupported container mount path')
    private_root(key.parent, 0)
    backup_set.verify(source, bot, operation, auth.read_key(key))
    return source, key, scratch


def arguments(bot, operation, source, key, work, image, name, cidfile, label):
    if not IMAGE.fullmatch(image):
        raise ValueError('an exact container image ID is required')
    if docker(['image', 'inspect', '--format', '{{.Id}}', image]).stdout.decode().strip() != image:
        raise ValueError('container image identity does not match')
    mount = lambda src, dst, readonly=False: ('type=bind,source=' + str(src) + ',target=' + dst
                                                + (',readonly' if readonly else ''))
    return DOCKER + ['create', '--rm', '--pull=never', '--name', name, '--cidfile', str(cidfile),
        '--label', 'org.t4panel.verify=' + label, '--network=none', '--read-only', '--cap-drop=ALL',
        '--security-opt=no-new-privileges', '--pids-limit=128', '--memory=1g', '--memory-swap=1g',
        '--cpus=1', '--user=0:0', '--tmpfs', '/tmp:rw,noexec,nosuid,nodev,size=64m',
        '--tmpfs', '/run:rw,noexec,nosuid,nodev,size=16m', '--log-driver=none',
        '--mount', mount(source, '/input/' + bot + '-' + operation, True),
        '--mount', mount(key, '/input/key', True), '--mount', mount(work, '/scratch'), image,
        bot, operation, '--backup', '/input/' + bot + '-' + operation,
        '--key-file', '/input/key', '--scratch-root', '/scratch']


def terminate(name, label):
    result = docker(['inspect', '--format', '{{index .Config.Labels "org.t4panel.verify"}}', name], check=False)
    if result.returncode == 0:
        if result.stdout.decode().strip() != label:
            raise RuntimeError('container identity changed; scratch retained')
        docker(['rm', '-f', name])
    else:
        docker(['version', '--format', '{{.Server.Version}}'])
    if docker(['inspect', name], check=False).returncode == 0:
        raise RuntimeError('verification container still exists; scratch retained')


def execute(args, directory):
    created = subprocess.run(args, env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=30, check=True).stdout.decode().strip()
    if not CONTAINER.fullmatch(created):
        raise RuntimeError('invalid verification container identity')
    with tempfile.TemporaryFile(dir=directory) as output:
        process = subprocess.Popen(DOCKER + ['start', '--attach', created], env=ENV,
                                   stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        try:
            deadline = time.monotonic() + TIMEOUT
            while process.poll() is None:
                if time.monotonic() >= deadline or os.fstat(output.fileno()).st_size > OUTPUT_LIMIT:
                    raise RuntimeError('isolated verification exceeded its time or output limit')
                time.sleep(.2)
            if process.returncode != 0 or os.fstat(output.fileno()).st_size > OUTPUT_LIMIT:
                raise RuntimeError('isolated verification container failed')
            output.seek(0)
            return json.loads(output.read(OUTPUT_LIMIT + 1))
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)


def checked_result(result, bot):
    fields = {'botId', 'verified', 'baseTableCount', 'databaseDefaults', 'gitIntegrityVerified',
              'inboxTotal', 'inboxQueued', 'inboxLeased', 'telegramStateIncluded', 'safeToActivate'}
    if (not isinstance(result, dict) or set(result) != fields or result['botId'] != bot
            or result['verified'] is not True or result['safeToActivate'] is not False
            or result['telegramStateIncluded'] is not False or type(result['gitIntegrityVerified']) is not bool):
        raise RuntimeError('isolated verification returned an invalid result')
    counts = ('baseTableCount', 'inboxTotal', 'inboxQueued', 'inboxLeased')
    if (any(type(result[key]) is not int or result[key] < 0 for key in counts)
            or result['baseTableCount'] > 5000 or result['inboxQueued'] + result['inboxLeased'] != result['inboxTotal']):
        raise RuntimeError('isolated verification returned invalid counts')
    defaults = result['databaseDefaults']
    if (not isinstance(defaults, dict) or set(defaults) != {'characterSet', 'collation'}
            or any(not isinstance(value, str) or not backup_set.SQL_NAME.fullmatch(value)
                   for value in defaults.values())):
        raise RuntimeError('isolated verification returned invalid database defaults')
    return {**result, 'containerIsolated': True}


def verify(bot, operation, source, key, scratch, image):
    if os.geteuid() != 0:
        raise PermissionError('isolated backup verification requires root')
    source, key, scratch = paths(bot, operation, source, key, scratch)
    with capacity.slot(scratch):
        directory = Path(tempfile.mkdtemp(prefix='t4panel-container-', dir=scratch))
        clean = False
        label = secrets.token_hex(16)
        name = 't4panel-verify-' + label
        try:
            work = directory / 'work'
            work.mkdir(mode=0o700)
            args = arguments(bot, operation, source, key, work, image, name, directory / 'cid', label)
            return checked_result(execute(args, directory), bot)
        finally:
            try:
                terminate(name, label)
                clean = True
            finally:
                if clean:
                    shutil.rmtree(directory)
