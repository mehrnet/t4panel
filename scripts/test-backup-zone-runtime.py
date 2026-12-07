#!/usr/bin/env python3
"""Run a restored synthetic bot through disposable PHP-FPM and PHP CLI."""
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import time

from t4panel_update_fastcgi import post

BOT = '8863203143'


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
user = www-data
group = www-data
listen = {socket_dir}/web.sock
listen.mode = 0666
pm = static
pm.max_children = 1
clear_env = yes
env[FIXTURE_DB_SOCKET] = {database_socket}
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


def drop_runtime_user():
    account = pwd.getpwnam('www-data')
    os.setgroups([])
    os.setgid(account.pw_gid)
    os.setuid(account.pw_uid)


def exercise(root, restored, tree, database_socket, client):
    root.chmod(0o711)
    restored.chmod(0o711)
    trees, sockets = root / 'trees', root / 'sockets'
    trees.mkdir(mode=0o755)
    sockets.mkdir(mode=0o755)
    target_tree = trees / BOT
    tree.rename(target_tree)
    target_tree.chmod(0o755)
    for name in ('config.php', 'secret.txt', 'runtime.php'):
        (target_tree / name).chmod(0o644)
    socket_dir = sockets / ('t4panel-' + BOT)
    socket_dir.mkdir(mode=0o755)
    subprocess.run(client + ['-e', "CREATE USER 'recovery'@'localhost' IDENTIFIED BY 'fixture'; "
                    "GRANT SELECT, INSERT ON source_db.* TO 'recovery'@'localhost'"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    process = pool(root, socket_dir, database_socket)
    try:
        assert post(BOT, trees, sockets, 'runtime.php', {'update_id': 42}, timeout=10) == 200
        result = subprocess.run(['php', str(target_tree / 'runtime.php'), 'cron'], check=True,
                                env={'PATH': os.environ['PATH'], 'FIXTURE_DB_SOCKET': str(database_socket)},
                                preexec_fn=drop_runtime_user, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert result.stdout == b'restored runtime ok'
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
