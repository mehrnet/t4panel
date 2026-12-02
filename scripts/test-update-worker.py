#!/usr/bin/env python3
"""Test protected update worker configuration and bot-scoped fencing."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile

from t4panel_update_store import UpdateStore
from t4panel_update_worker import run_one

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-worker-') as name:
        root = Path(name)
        manager, _readiness, _runtime, _locks = FIXTURE.fixture(root)
        inbox, settings, webhook = (root / part for part in ('inbox', 'settings', 'webhook'))
        for directory in (inbox, settings, webhook):
            directory.mkdir(mode=0o700)
        for bot in (BOT, PEER):
            UpdateStore.provision(bot, inbox, owner=os.geteuid())
            path = settings / (bot + '.json')
            path.write_text(json.dumps({'schema': 1, 'botId': bot, 'script': 'index.php', 'host': 'bot.example'}))
            path.chmod(0o600)
            path = webhook / (bot + '.json')
            path.write_text(json.dumps({'schema': 1, 'botId': bot, 'token': bot + ':' + 'A' * 24,
                'target': f'http://127.0.0.1:19000/{bot}', 'apiHost': '127.0.0.1',
                'apiPort': 48081, 'secretToken': 'receiver-secret'}))
            path.chmod(0o600)
        for bot in (BOT, PEER):
            store = UpdateStore(bot, inbox, owner=os.geteuid())
            store.enqueue({'update_id': 1})
            store.close()
        seen = []
        def deliver(bot, *_args, **kwargs):
            seen.append((bot, kwargs['secret_token']))
            return 200
        def tick(bot):
            return run_one(bot, manager, settings_root=settings, webhook_root=webhook, inbox_root=inbox,
                           port=19000, tree_root='/unused', socket_root='/unused', deliver=deliver)
        assert tick(BOT) == {'state': 'stopped'}
        manager.start(BOT, timeout=0)
        assert tick(BOT) == {'state': 'succeeded', 'updateId': 1}
        assert seen == [(BOT, 'receiver-secret')]
        assert tick(PEER) == {'state': 'stopped'}
        path = settings / (BOT + '.json')
        path.chmod(0o644)
        try:
            tick(BOT)
        except ValueError:
            pass
        else:
            raise AssertionError('unsafe delivery configuration accepted')
        assert seen == [(BOT, 'receiver-secret')]
        peer = UpdateStore(PEER, inbox, owner=os.geteuid())
        try:
            assert peer.stats()['total'] == 1
        finally:
            peer.close()
    print('protected worker settings, lifecycle fencing and peer isolation passed')


if __name__ == '__main__':
    run()
