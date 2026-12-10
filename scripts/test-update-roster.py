#!/usr/bin/env python3
"""Exercise protected, live test-bot admission without interrupting a peer."""
from http.client import HTTPConnection
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Event, Thread
import time

from t4panel_update_roster import read
from t4panel_update_runtime import Runtime
from t4panel_update_store import UpdateStore

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def publish(path, bots):
    temporary = path.with_suffix('.next')
    temporary.write_text(json.dumps({'schema': 1, 'botIds': bots}))
    temporary.chmod(0o600)
    os.replace(temporary, path)


def rejects(path):
    try:
        read(path, owner=os.geteuid())
    except (OSError, ValueError, TypeError):
        return
    raise AssertionError('unsafe update roster was accepted')


def validate_reader(path):
    publish(path, [BOT])
    assert read(path, owner=os.geteuid()) == (BOT,)
    for bots in ([BOT, BOT], ['7654321098'], [None], []):
        publish(path, bots)
        rejects(path)
    path.write_text('{"schema":1,"schema":1,"botIds":["' + BOT + '"]}')
    rejects(path)
    publish(path, [BOT])
    path.chmod(0o644)
    rejects(path)
    path.unlink()
    path.symlink_to('missing')
    rejects(path)
    path.unlink()


def prepare_bot(bot, port, settings, webhook, inbox):
    UpdateStore.provision(bot, inbox, owner=os.geteuid())
    data = {'schema': 1, 'botId': bot, 'script': 'index.php', 'host': 'bot.example'}
    path = settings / (bot + '.json')
    path.write_text(json.dumps(data)); path.chmod(0o600)
    data = {'schema': 1, 'botId': bot, 'token': bot + ':' + 'A' * 24,
            'target': f'http://127.0.0.1:{port}/{bot}', 'apiHost': '127.0.0.1',
            'apiPort': 48081, 'secretToken': 'receiver-secret'}
    path = webhook / (bot + '.json')
    path.write_text(json.dumps(data)); path.chmod(0o600)


def request(port, bot, update_id):
    connection = HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        body = json.dumps({'update_id': update_id}).encode()
        connection.request('POST', '/' + bot, body, {'X-Telegram-Bot-Api-Secret-Token': 'receiver-secret'})
        response = connection.getresponse(); response.read()
        return response.status
    finally:
        connection.close()


def wait_for(predicate):
    deadline = time.monotonic() + 10
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError('update roster fixture timed out')
        time.sleep(.05)


def exercise(port, path, settings, webhook, inbox, manager, events):
    entered, peer_done, release = events
    assert request(port, BOT, 10) == 200 and entered.wait(5)
    assert request(port, PEER, 20) == 404
    publish(path, [BOT, PEER])
    time.sleep(.6)
    assert request(port, PEER, 20) == 404
    prepare_bot(PEER, port, settings, webhook, inbox)
    manager.start(PEER, timeout=0)
    wait_for(lambda: request(port, PEER, 20) == 200)
    assert peer_done.wait(5), 'peer was blocked by the first bot'
    publish(path, [BOT])
    time.sleep(.6)
    assert request(port, PEER, 21) == 200, 'removal interrupted a running bot'
    path.write_text('{')
    time.sleep(.6)
    assert request(port, PEER, 22) == 200, 'invalid roster interrupted a running bot'
    release.set()


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-update-roster-') as name:
        root = Path(name)
        manager, _readiness, _runtime, _locks = FIXTURE.fixture(root)
        inbox, settings, webhook = (root / part for part in ('inbox', 'settings', 'webhook'))
        for directory in (inbox, settings, webhook):
            directory.mkdir(mode=0o700)
        path = settings / 'roster.json'
        validate_reader(path)
        publish(path, [BOT])
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
        prepare_bot(BOT, port, settings, webhook, inbox)
        manager.start(BOT, timeout=0)
        entered, peer_done, release, stop = Event(), Event(), Event(), Event()
        def deliver(bot, *_args, **_kwargs):
            if bot == BOT:
                entered.set(); release.wait(10)
            else:
                peer_done.set()
            return 200
        runtime = Runtime([BOT], port, manager, settings=settings, webhooks=webhook, inbox=inbox,
                          trees='/unused', sockets='/unused', deliver=deliver, concurrency=2,
                          roster_path=path, roster_interval=.1)
        thread = Thread(target=runtime.run, args=(stop,), daemon=True); thread.start()
        try:
            exercise(port, path, settings, webhook, inbox, manager, (entered, peer_done, release))
        finally:
            release.set(); stop.set(); thread.join(timeout=10)
        assert not thread.is_alive()
    print('protected live update roster preserves the peer during admission and invalid changes')


if __name__ == '__main__':
    run()
