#!/usr/bin/env python3
"""Exercise the fixed pilot FPM helper on a disposable GitHub runner."""
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
import time
from unittest import mock

import t4panel_pilot_fpm_identity as IDENTITY
import t4panel_pilot_selected_php as SELECTED
from t4panel_pilot_selected_php import SelectedPHP, cli_path, trusted_file
import test_pilot_relocated_php as RELOCATED

TREE = Path('/t4panel')
RUNTIME = IDENTITY.RUNTIME
CONFIG = IDENTITY.BOOTSTRAP.parent
UNIT = IDENTITY.UNIT
USER = IDENTITY.USER


def command(*args, **kwargs):
    return subprocess.run(args, check=True, timeout=15, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, **kwargs)


def require_empty_runner(existing_tree=False, relocated=False):
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    paths = (RUNTIME, CONFIG) if existing_tree else (TREE, RUNTIME, CONFIG)
    if any(os.path.lexists(path) for path in paths):
        raise RuntimeError('refusing to replace existing paths')
    if relocated and os.path.lexists(RELOCATED.PREFIX):
        raise RuntimeError('refusing to replace an existing PHP prefix')
    if existing_tree and (not TREE.is_dir() or TREE.is_symlink() or TREE.stat().st_uid != 0
                          or {path.name for path in TREE.iterdir()} != {IDENTITY.BOT}):
        raise RuntimeError('invalid disposable pilot tree')
    try:
        pwd.getpwnam(USER)
        raise RuntimeError('refusing to replace an existing user')
    except KeyError:
        pass
    unit = subprocess.run(['systemctl', 'show', UNIT, '--property=LoadState', '--value'],
                          capture_output=True, text=True, timeout=5)
    if unit.returncode == 0 and unit.stdout.strip() != 'not-found':
        raise RuntimeError('refusing to replace an existing service')


def setup(root, existing_tree=False, relocated=False, mysql=False):
    command('useradd', '--system', '--no-create-home', '--user-group', USER)
    account = pwd.getpwnam(USER)
    if not existing_tree:
        TREE.mkdir(mode=0o755)
        (TREE / IDENTITY.BOT).mkdir(mode=0o755)
        (TREE / IDENTITY.BOT / 'config.php').write_text("<?php $test = 'fixture';\n")
    RUNTIME.mkdir(mode=0o750)
    os.chown(RUNTIME, account.pw_uid, account.pw_gid)
    CONFIG.mkdir(mode=0o755)
    shutil.copyfile(Path(__file__).resolve().parents[1] / 'deploy/pizza-pilot/bootstrap.php', IDENTITY.BOOTSTRAP)
    IDENTITY.BOOTSTRAP.chmod(0o644)
    bootstrap = ''
    environment = []
    if mysql:
        tree = TREE / IDENTITY.BOT
        tree.chmod(0o755)
        lock = tree / '.botsaz-execution.lock'
        lock.touch(mode=0o600)
        os.chown(lock, account.pw_uid, account.pw_gid)
        bootstrap = f'php_admin_value[auto_prepend_file] = {IDENTITY.BOOTSTRAP}'
        environment = ['--setenv=BOTSAZ_INSTANCE_DIR=' + str(tree), '--setenv=BOTSAZ_TENANT_ROOT=' + str(TREE)]
    config = root / 'fpm.conf'
    config.write_text(f'''[global]
daemonize = no
error_log = {RUNTIME}/fpm.log
pid = {RUNTIME}/fpm.pid
[fixture]
user = {USER}
group = {USER}
listen = {RUNTIME}/web.sock
listen.mode = 0600
pm = static
pm.max_children = 1
clear_env = {'no' if mysql else 'yes'}
php_admin_flag[opcache.enable] = off
{bootstrap}
''')
    candidates = sorted(Path('/usr/sbin').glob('php-fpm[0-9]*'))
    options = ['-d', 'extension=mysqlnd', '-d', 'extension=mysqli'] if mysql else []
    if mysql:
        candidates = [candidate for candidate in candidates if subprocess.run(
            [str(candidate), '-n', *options, '-m'], capture_output=True, text=True, timeout=5
        ).stdout.splitlines().count('mysqli') == 1]
    if not candidates:
        raise RuntimeError('PHP-FPM not installed')
    binary = RELOCATED.prepare(candidates[-1]) if relocated else candidates[-1]
    command('systemd-run', '--unit=' + UNIT.removesuffix('.service'), '--property=User=' + USER,
            '--property=Group=' + USER, '--property=Type=exec', *environment,
            str(binary), '-n', *options, '-F', '-y', str(config))
    for _ in range(100):
        if (RUNTIME / 'web.sock').exists():
            return
        time.sleep(.1)
    raise RuntimeError('disposable PHP-FPM did not start')


def call(*args):
    script = Path(__file__).with_name('t4panel_pilot_opcache.py')
    return subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True, timeout=15)


def exercise():
    expected = {'botId': IDENTITY.BOT, 'opcacheEnabled': False, 'invalidated': False, 'serviceRestarted': False}
    result = call()
    assert result.returncode == 0 and json.loads(result.stdout) == expected and not result.stderr
    assert not list(RUNTIME.glob('.t4panel-opcache-*.php'))
    selected = SelectedPHP(IDENTITY.FpmIdentity())
    assert selected.version.startswith(cli_path(selected.fpm)[1] + '.')
    selected.verify()
    with mock.patch.object(SELECTED, 'same_mount', return_value=False):
        try:
            selected.verify()
            raise AssertionError('different process mount accepted')
        except RuntimeError:
            pass
    try:
        cli_path('/tmp/php-fpm8.5')
        raise AssertionError('untrusted PHP path accepted')
    except ValueError:
        pass
    with tempfile.TemporaryDirectory(prefix='t4panel-untrusted-php-') as name:
        try:
            trusted_file(Path(name) / 'php')
            raise AssertionError('untrusted PHP path accepted')
        except ValueError:
            pass
    denied = call('/some/other/bot')
    assert denied.returncode != 0 and not denied.stdout
    with IDENTITY.BOOTSTRAP.open('a') as source:
        source.write('\n// synthetic corruption\n')
    denied = call()
    assert denied.returncode != 0 and not denied.stdout
    assert not list(RUNTIME.glob('.t4panel-opcache-*.php'))
    command('systemctl', 'stop', UNIT)
    denied = call()
    assert denied.returncode != 0 and not denied.stdout


def cleanup(existing_tree=False):
    subprocess.run(['systemctl', 'stop', UNIT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    subprocess.run(['systemctl', 'reset-failed', UNIT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    RELOCATED.restore()
    paths = (RUNTIME, CONFIG) if existing_tree else (TREE, RUNTIME, CONFIG)
    for path in paths:
        if path.exists():
            shutil.rmtree(path)
    subprocess.run(['userdel', USER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)


def main():
    require_empty_runner()
    try:
        with tempfile.TemporaryDirectory(prefix='t4panel-fpm-systemd-') as name:
            root = Path(name)
            root.chmod(0o755)
            setup(root)
            exercise()
    finally:
        cleanup()
    print('fixed pilot FPM identity, disabled cache, argument denial and stopped-service denial passed')


if __name__ == '__main__':
    main()
