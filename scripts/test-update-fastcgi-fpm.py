#!/usr/bin/env python3
"""Send an isolated update through a real disposable PHP-FPM pool."""
from http.client import HTTPConnection
import grp
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Thread
import time

from t4panel_update_fastcgi import post
from t4panel_update_config import load as load_delivery
from t4panel_update_lifecycle import dispatch_guarded
from t4panel_update_server import Server
from t4panel_update_store import UpdateStore

BOT = '8863203143'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def php_fpm():
    direct = shutil.which('php-fpm')
    candidates = sorted(Path('/usr/sbin').glob('php-fpm[0-9]*'))
    if direct:
        return direct
    if candidates:
        return str(candidates[-1])
    raise RuntimeError('PHP-FPM is not installed')


def webhook(server, update):
    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
    try:
        connection.request('POST', '/' + BOT, json.dumps(update).encode(),
                           {'X-Telegram-Bot-Api-Secret-Token': 'local-secret'})
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def exercise_dispatch(root, trees, sockets, manager):
    inbox, config, settings = root / 'inbox', root / 'config', root / 'settings'
    inbox.mkdir(mode=0o700)
    UpdateStore.provision(BOT, inbox)
    config.mkdir(mode=0o700)
    settings.mkdir(mode=0o700)
    with Server(('127.0.0.1', 0), config, inbox) as server:
        document = {'schema': 1, 'botId': BOT, 'token': BOT + ':' + 'A' * 24,
                    'target': f'http://127.0.0.1:{server.server_port}/{BOT}',
                    'apiHost': '127.0.0.1', 'apiPort': 48081, 'secretToken': 'local-secret'}
        path = config / (BOT + '.json')
        path.write_text(json.dumps(document))
        path.chmod(0o600)
        delivery_path = settings / (BOT + '.json')
        delivery_path.write_text(json.dumps({'schema': 1, 'botId': BOT, 'script': 'bot.php',
            'host': 'bot.example.test', 'remoteAddress': '149.154.167.99',
            'queryParams': {'secret': 'fixture-query-secret'}}))
        delivery_path.chmod(0o600)
        delivery = load_delivery(BOT, root=settings, webhook_root=config, port=server.server_port)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        store = UpdateStore(BOT, inbox)
        try:
            update = {'update_id': 42, 'message': {'text': 'x' * 70000}}
            assert webhook(server, update) == 200
            assert webhook(server, update) == 200
            dispatch = lambda: dispatch_guarded(store, manager, tree_root=trees, socket_root=sockets,
                script=delivery['script'], host=delivery['host'], secret_token=delivery['secretToken'],
                remote_addr=delivery['remoteAddress'], query_params=delivery['queryParams'])
            started = time.monotonic()
            assert dispatch() == {'state': 'succeeded', 'updateId': 42}
            assert time.monotonic() - started >= 0.3, 'dispatch acknowledged before PHP shutdown finished'
            assert webhook(server, update) == 200 and store.stats()['total'] == 0
            assert webhook(server, {'update_id': 42}) == 503
            assert webhook(server, {'update_id': 43}) == 200
            assert dispatch() == {'state': 'uncertain', 'updateId': 43}
            assert store.uncertain()[0]['updateId'] == 43
            assert manager.stop(BOT, timeout=0)['state'] == 'stopped'
            assert webhook(server, {'update_id': 44}) == 200
            assert dispatch() == {'state': 'stopped'}
            manager.start(BOT, timeout=0)
            assert dispatch() == {'state': 'blocked_uncertain'}
        finally:
            store.close()
            server.shutdown()
            worker.join(timeout=5)
    store = UpdateStore(BOT, inbox)
    try:
        assert store.uncertain()[0]['updateId'] == 43
    finally:
        store.close()


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-fpm-update-') as name:
        root = Path(name)
        root.chmod(0o755)
        manager, _readiness, runtime_root, _locks = FIXTURE.fixture(root)
        gid = grp.getgrnam('www-data').gr_gid
        for bot in FIXTURE.BOTS:
            os.chown(runtime_root / bot, 0, gid)
            os.chown(runtime_root / bot / 'execution.lock', 0, gid)
        manager.group_for_bot = lambda _bot: gid
        manager.start(BOT, timeout=0)
        trees, sockets = root / 'trees', root / 'sockets'
        tree, runtime = trees / BOT, sockets / ('t4panel-' + BOT)
        tree.mkdir(parents=True, mode=0o755)
        runtime.mkdir(parents=True, mode=0o755)
        (tree / 'bot.php').write_text('''<?php
$input = json_decode(file_get_contents('php://input'), true);
if ($_SERVER['REQUEST_METHOD'] !== 'POST' || ($_SERVER['HTTP_HOST'] ?? '') !== 'bot.example.test'
    || ($_SERVER['HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN'] ?? '') !== 'local-secret'
    || ($_SERVER['REMOTE_ADDR'] ?? '') !== '149.154.167.99'
    || ($_GET['secret'] ?? '') !== 'fixture-query-secret'
    || ($input['update_id'] ?? null) !== 42
    || strlen($input['message']['text'] ?? '') !== 70000) {
    http_response_code(422);
}
header('Content-Type: text/plain');
echo 'done';
if (($input['update_id'] ?? null) === 42) {
    fastcgi_finish_request();
    register_shutdown_function(static function () { usleep(400000); });
}
''')
        bootstrap = root / 'bootstrap.php'
        shutil.copy2(Path(__file__).resolve().parents[1] / 'deploy/runtime/php/bootstrap.php', bootstrap)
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
env[T4PANEL_BOT_ID] = {BOT}
env[T4PANEL_TENANT_ROOT] = {trees}
env[T4PANEL_BOT_ROOT] = {tree}
env[T4PANEL_RUNTIME_ROOT] = {runtime_root}
env[T4PANEL_RUNTIME_DIR] = {runtime_root / BOT}
env[T4PANEL_LIFECYCLE_STATE_ROOT] = {manager.state_root}
php_admin_value[auto_prepend_file] = {bootstrap}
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
                        host='bot.example.test', secret_token='local-secret',
                        remote_addr='149.154.167.99', query_params={'secret': 'fixture-query-secret'}) == 200
            intent = manager.state_root / (BOT + '.migration-intent')
            intent.write_text('{}')
            intent.chmod(0o600)
            assert post(BOT, trees, sockets, 'bot.php',
                        {'update_id': 42, 'message': {'text': 'x' * 70000}},
                        host='bot.example.test', secret_token='local-secret',
                        remote_addr='149.154.167.99', query_params={'secret': 'fixture-query-secret'}) == 503
            intent.unlink()
            assert post(BOT, trees, sockets, 'bot.php', {'update_id': 42}) == 422
            exercise_dispatch(root, trees, sockets, manager)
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
