#!/usr/bin/env python3
"""Send an isolated update through a real disposable PHP-FPM pool."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from t4panel_update_fastcgi import post
from t4panel_update_dispatch import dispatch_one
from t4panel_update_store import UpdateStore

BOT = '8863203143'


def php_fpm():
    direct = shutil.which('php-fpm')
    candidates = sorted(Path('/usr/sbin').glob('php-fpm[0-9]*'))
    if direct:
        return direct
    if candidates:
        return str(candidates[-1])
    raise RuntimeError('PHP-FPM is not installed')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-fpm-update-') as name:
        root = Path(name)
        root.chmod(0o755)
        trees, sockets = root / 'trees', root / 'sockets'
        tree, runtime = trees / BOT, sockets / ('t4panel-' + BOT)
        tree.mkdir(parents=True, mode=0o755)
        runtime.mkdir(parents=True, mode=0o755)
        (tree / 'bot.php').write_text('''<?php
$input = json_decode(file_get_contents('php://input'), true);
if ($_SERVER['REQUEST_METHOD'] !== 'POST' || ($_SERVER['HTTP_HOST'] ?? '') !== 'bot.example.test'
    || ($_SERVER['HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN'] ?? '') !== 'local-secret'
    || ($input['update_id'] ?? null) !== 42
    || strlen($input['message']['text'] ?? '') !== 70000) {
    http_response_code(422);
}
header('Content-Type: text/plain');
echo 'done';
''')
        config = root / 'fpm.conf'
        config.write_text(f'''[global]
daemonize = no
error_log = {root}/fpm.log
pid = {root}/fpm.pid
[test]
user = www-data
group = www-data
listen = {runtime}/web.sock
listen.mode = 0660
pm = static
pm.max_children = 1
clear_env = yes
''')
        process = subprocess.Popen([php_fpm(), '-F', '-y', str(config)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 10
            while not (runtime / 'web.sock').exists():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError('disposable PHP-FPM pool failed to start')
                time.sleep(0.05)
            assert post(BOT, trees, sockets, 'bot.php',
                        {'update_id': 42, 'message': {'text': 'x' * 70000}},
                        host='bot.example.test', secret_token='local-secret') == 200
            assert post(BOT, trees, sockets, 'bot.php', {'update_id': 42}) == 422
            inbox = root / 'inbox'
            inbox.mkdir(mode=0o700)
            store = UpdateStore(BOT, inbox)
            try:
                store.enqueue({'update_id': 42, 'message': {'text': 'x' * 70000}})
                dispatch = lambda: dispatch_one(store, tree_root=trees, socket_root=sockets,
                    script='bot.php', host='bot.example.test', secret_token='local-secret',
                    can_run=lambda _bot: True)
                assert dispatch() == {'state': 'succeeded', 'updateId': 42}
                store.enqueue({'update_id': 43})
                assert dispatch() == {'state': 'uncertain', 'updateId': 43}
                assert store.uncertain()[0]['updateId'] == 43
            finally:
                store.close()
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
    print('isolated PHP-FPM accepted a full bot-scoped POST and returned its actual status')


if __name__ == '__main__':
    run()
