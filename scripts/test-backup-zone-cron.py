#!/usr/bin/env python3
"""Configure the real pilot cron runner inside the disposable target container."""
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys

BOT = '8863203143'
ACCOUNT = 't4b' + BOT
REPO = Path('/t4')
STATE = Path('/var/lib/t4panel-lifecycle')


def file(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(mode)


def prepare_database_socket(database_socket):
    root = Path('/run/mysqld')
    root.mkdir(mode=0o755)
    (root / 'mysqld.sock').symlink_to(database_socket)


def prepare_runtime(database_socket):
    account = pwd.getpwnam(ACCOUNT)
    runtime = Path('/run/t4panel-runtime') / BOT
    runtime.mkdir(parents=True, mode=0o750)
    os.chown(runtime, 0, account.pw_gid)
    runtime.chmod(0o750)
    lock = runtime / 'execution.lock'
    lock.touch(mode=0o640)
    os.chown(lock, 0, account.pw_gid)
    Path('/run/lock').mkdir(exist_ok=True)
    (Path('/run/lock') / f't4panel-{BOT}-php.lock').touch(mode=0o600)
    prepare_database_socket(database_socket)
    bootstrap = Path('/opt/t4panel/runtime/php/bootstrap.php')
    bootstrap.parent.mkdir(parents=True)
    shutil.copyfile(REPO / 'deploy/runtime/php/bootstrap.php', bootstrap)
    bootstrap.chmod(0o644)
    return runtime, bootstrap


def prepare_version():
    version = subprocess.check_output(['php', '-r', 'echo PHP_MAJOR_VERSION.".".PHP_MINOR_VERSION;'],
                                      text=True).strip()
    if version not in ('8.2', '8.3', '8.4', '8.5', '8.6'):
        raise RuntimeError('unsupported fixture PHP version')
    pool = Path('/etc/t4panel/php-fpm') / version / 'pools' / (BOT + '.conf')
    file(pool, f'; Generated for PHP {version}\n')
    if version != '8.2':
        root = Path('/opt/t4panel/php') / version
        binary = root / 'usr/bin' / ('php' + version)
        binary.parent.mkdir(parents=True)
        binary.symlink_to(Path('/usr/bin') / ('php' + version))
        config = root / 'config'
        config.mkdir(parents=True)
        (config / 'php.ini').symlink_to(Path('/etc/php') / version / 'cli/php.ini')
        (config / 'conf.d').symlink_to(Path('/etc/php') / version / 'cli/conf.d')
    return version


def prepare_guards():
    libexec = Path('/usr/local/libexec/t4panel')
    for name in ('check-t4panel-lifecycle.py', 'check-t4panel-scheduler-owner.py',
                 't4panel_scheduler_owner.py'):
        shutil.copyfile(REPO / 'scripts' / name, libexec / name)
        (libexec / name).chmod(0o755 if name.startswith('check-') else 0o644)
    file(Path('/etc/t4panel-scheduler/entrypoints') / (BOT + '.json'),
         json.dumps({'schema': 1, 'botId': BOT, 'path': 'runtime.php'}))
    lifecycle('running')
    owner('shared')


def lifecycle(state):
    file(STATE / (BOT + '.json'), json.dumps({'schema': 1, 'botId': BOT, 'state': state, 'updatedAt': 1}))


def owner(value):
    file(STATE / ('scheduler-owner-' + BOT + '.json'), json.dumps({'schema': 1, 'botId': BOT, 'owner': value}))


def runner(expected):
    env = {'PATH': '/usr/bin:/bin', 'PYTHONPATH': '/t4/scripts:/t4/deploy/shared-scheduler',
           'T4PANEL_SCHEDULER_CGROUP': '0'}
    process = subprocess.run([sys.executable, str(REPO / 'deploy/shared-scheduler/run-cron.py'), BOT],
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
    if process.returncode != expected:
        raise RuntimeError(f'cron runner returned {process.returncode}: {process.stderr.decode(errors="replace")}')
    if expected == 0:
        assert process.stdout == b'restored runtime ok'


def exercise():
    lifecycle('stopped')
    runner(75)
    lifecycle('running')
    owner('legacy')
    runner(75)
    owner('shared')
    runner(0)
