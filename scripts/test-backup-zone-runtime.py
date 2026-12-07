#!/usr/bin/env python3
"""Run a restored synthetic bot through disposable PHP-FPM and PHP CLI."""
import os
import importlib.util
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import time

from t4panel_update_fastcgi import post

BOT = '8863203143'
SPEC = importlib.util.spec_from_file_location('cron', Path('/t4/scripts/test-backup-zone-cron.py'))
cron = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cron)


def php_fpm():
    binary = shutil.which('php-fpm')
    candidates = sorted(Path('/usr/sbin').glob('php-fpm[0-9]*'))
    if not binary and not candidates:
        raise RuntimeError('PHP-FPM is unavailable')
    return binary or str(candidates[-1])


def pool(root, socket_dir, database_socket):
    path = root / 'fpm.conf'
    path.write_text(f'''[global]
daemonize = no
error_log = {root}/fpm.log
pid = {root}/fpm.pid
[fixture]
user = {cron.ACCOUNT}
group = {cron.ACCOUNT}
listen = {socket_dir}/web.sock
listen.mode = 0666
pm = static
pm.max_children = 1
clear_env = yes
env[FIXTURE_DB_SOCKET] = {database_socket}
env[T4PANEL_BOT_ID] = {BOT}
env[T4PANEL_TENANT_ROOT] = /t4panel
env[T4PANEL_BOT_ROOT] = /t4panel/{BOT}
env[T4PANEL_RUNTIME_ROOT] = /run/t4panel-runtime
env[T4PANEL_RUNTIME_DIR] = /run/t4panel-runtime/{BOT}
env[T4PANEL_LIFECYCLE_STATE_ROOT] = /var/lib/t4panel-lifecycle
php_admin_value[auto_prepend_file] = /opt/t4panel/runtime/php/bootstrap.php
''')
    process = subprocess.Popen([php_fpm(), '-F', '-y', str(path)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 10
    while not (socket_dir / 'web.sock').exists():
        if process.poll() is not None or time.monotonic() >= deadline:
            process.terminate()
            process.wait(timeout=5)
            raise RuntimeError('restored PHP-FPM pool failed to start')
        time.sleep(.05)
    return process


def exercise(root, restored, tree, database_socket, client):
    root.chmod(0o711)
    restored.chmod(0o711)
    trees, sockets = Path('/t4panel'), root / 'sockets'
    sockets.mkdir(mode=0o755)
    target_tree = trees / BOT
    shutil.copytree(tree, target_tree, symlinks=True)
    account = pwd.getpwnam(cron.ACCOUNT)
    for name in ('config.php', 'secret.txt', 'runtime.php'):
        path = target_tree / name
        path.chmod(0o600 if name != 'runtime.php' else 0o640)
        os.chown(path, account.pw_uid, account.pw_gid)
    target_tree.chmod(0o770)
    os.chown(target_tree, account.pw_uid, account.pw_gid)
    peer_id = subprocess.check_output(['/usr/sbin/runuser', '--user', 't4b8973044179', '--', 'id', '-u'])
    assert int(peer_id) not in (0, account.pw_uid)
    for action, path in (('cat', target_tree / 'secret.txt'), ('touch', target_tree / 'peer-write')):
        denied = subprocess.run(['/usr/sbin/runuser', '--user', 't4b8973044179', '--', action, str(path)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert denied.returncode != 0, 'another tenant could access the restored tree'
    cron.prepare_runtime(database_socket)
    cron.prepare_version()
    cron.prepare_guards()
    socket_dir = sockets / ('t4panel-' + BOT)
    socket_dir.mkdir(mode=0o755)
    subprocess.run(client + ['-e', "CREATE USER 'recovery'@'localhost' IDENTIFIED BY 'fixture'; "
                    "GRANT SELECT, INSERT ON source_db.* TO 'recovery'@'localhost'"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    process = pool(root, socket_dir, database_socket)
    try:
        assert post(BOT, trees, sockets, 'runtime.php', {'update_id': 42}, timeout=10) == 200
        cron.lifecycle('stopped')
        assert post(BOT, trees, sockets, 'runtime.php', {'update_id': 43}, timeout=10) == 503
        cron.exercise()
        output = target_tree / 'runtime-output.log'
        assert output.read_text() == 'webhook\ncron\n'
        assert output.stat().st_uid == account.pw_uid
        rows = subprocess.check_output(client + ['--batch', '--skip-column-names', 'source_db', '-e',
                                                'SELECT kind FROM runtime_events ORDER BY kind'])
        assert rows.splitlines() == [b'cron', b'webhook']
    except Exception:
        log = root / 'fpm.log'
        if log.exists():
            print(log.read_text(errors='replace'), file=sys.stderr)
        raise
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
