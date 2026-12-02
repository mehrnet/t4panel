#!/usr/bin/env python3
"""Rehearse update runtime crash recovery in isolated transient systemd units."""
from http.client import HTTPConnection
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
from threading import Event
import time

from t4panel_update_runtime import Runtime
from t4panel_update_status import observe
from t4panel_update_store import UpdateStore

BOT = '8863203143'
SCRIPTS = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('fixture', SCRIPTS / 'test-t4panel-lifecycle.py')
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def command(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def wait_for(predicate, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError('systemd update runtime fixture timed out')


def child(root, port):
    root = Path(root)
    manager = FIXTURE.LIFECYCLE.Manager(FIXTURE.Readiness(), state_root=root / 'state',
        runtime_root=root / 'runtime', scheduler_lock_root=root / 'locks',
        root_uid=0, group_for_bot=lambda _bot: 0)
    def deliver(_bot, _trees, _sockets, _script, _update, **_kwargs):
        (root / 'executing').write_text('started')
        time.sleep(120)
        return 200
    runtime = Runtime([BOT], port, manager, settings=root / 'settings', webhooks=root / 'webhooks',
                      inbox=root / 'inbox', trees='/unused', sockets='/unused', deliver=deliver,
                      status_root=root / 'status')
    runtime.run(Event())


def post(port):
    try:
        connection = HTTPConnection('127.0.0.1', port, timeout=1)
        try:
            connection.request('POST', '/' + BOT, b'{"update_id":42}',
                               {'X-Telegram-Bot-Api-Secret-Token': 'receiver-secret'})
            response = connection.getresponse()
            response.read()
            return response.status == 200
        finally:
            connection.close()
    except OSError:
        return False


def start(root, port, unit):
    command('systemd-run', '--quiet', '--unit', unit, '--property=Type=exec',
            '--property=NoNewPrivileges=yes', '--property=ProtectSystem=strict',
            '--property=ProtectHome=yes', '--property=PrivateTmp=yes',
            '--property=ReadWritePaths=' + str(root), '/usr/bin/python3',
            str(root / 'scripts/test-update-systemd.py'), 'child', str(root), str(port))


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-updates-ci-', dir='/run') as name:
        root = Path(name)
        shutil.copytree(SCRIPTS, root / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        manager, _readiness, _runtime, _locks = FIXTURE.fixture(root)
        for directory in ('inbox', 'settings', 'webhooks', 'status'):
            (root / directory).mkdir(mode=0o700)
        UpdateStore.provision(BOT, root / 'inbox')
        manager.start(BOT, timeout=0)
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        settings = root / 'settings' / (BOT + '.json')
        settings.write_text(json.dumps({'schema': 1, 'botId': BOT, 'script': 'index.php', 'host': 'bot.example'}))
        settings.chmod(0o600)
        webhook = root / 'webhooks' / (BOT + '.json')
        webhook.write_text(json.dumps({'schema': 1, 'botId': BOT, 'token': BOT + ':' + 'A' * 24,
            'target': f'http://127.0.0.1:{port}/{BOT}', 'apiHost': '127.0.0.1',
            'apiPort': 48081, 'secretToken': 'receiver-secret'}))
        webhook.chmod(0o600)
        units = [f't4panel-ci-updates-{os.getpid()}-{number}' for number in (1, 2)]
        try:
            start(root, port, units[0])
            wait_for(lambda: post(port))
            wait_for(lambda: (root / 'executing').exists())
            command('systemctl', 'kill', '--signal=KILL', units[0] + '.service')
            wait_for(lambda: subprocess.run(['systemctl', 'is-active', '--quiet', units[0] + '.service']).returncode != 0)
            store = UpdateStore(BOT, root / 'inbox')
            try:
                assert store.has_started() and store.stats()['total'] == 1
                store.db.execute('UPDATE updates SET lease_until=0 WHERE update_id=42')
                assert store.uncertain()[0]['updateId'] == 42
            finally:
                store.close()
            (root / 'executing').unlink()
            start(root, port, units[1])
            wait_for(lambda: post(port))
            wait_for(lambda: observe(root / 'status', BOT)['state'] == 'blocked_uncertain')
            assert not (root / 'executing').exists()
            store = UpdateStore(BOT, root / 'inbox')
            try:
                assert store.uncertain()[0]['updateId'] == 42 and store.stats()['total'] == 1
            finally:
                store.close()
        finally:
            for unit in units:
                subprocess.run(['systemctl', 'stop', unit + '.service'], check=False, capture_output=True)
                subprocess.run(['systemctl', 'reset-failed', unit + '.service'], check=False, capture_output=True)
    print('systemd update worker crash, restart and uncertain execution fencing passed')


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == 'child':
        child(sys.argv[2], int(sys.argv[3]))
    else:
        run()
