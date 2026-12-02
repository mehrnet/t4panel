#!/usr/bin/env python3
"""Validate protected bot-scoped update delivery configuration."""
import json
import os
from pathlib import Path
import tempfile

import t4panel_update_config as config

BOT, PEER = '8863203143', '8973044179'


def rejected(callback):
    try:
        callback()
    except (ValueError, OSError):
        return
    raise AssertionError('unsafe update configuration was accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-update-config-') as name:
        root = Path(name)
        settings, webhook = root / 'settings', root / 'webhook'
        settings.mkdir(mode=0o700)
        webhook.mkdir(mode=0o700)
        data = {'schema': 1, 'botId': BOT, 'script': 'index.php', 'host': 'bot.example.test',
                'remoteAddress': '127.0.0.1', 'queryParams': {'secret': 'fixture-secret'}}
        path = settings / (BOT + '.json')
        path.write_text(json.dumps(data))
        path.chmod(0o600)
        hook = webhook / (BOT + '.json')
        hook_data = {'schema': 1, 'botId': BOT, 'token': BOT + ':' + 'A' * 24,
                     'target': f'http://127.0.0.1:19000/{BOT}', 'apiHost': '127.0.0.1',
                     'apiPort': 48081, 'secretToken': 'receiver-secret'}
        hook.write_text(json.dumps(hook_data))
        hook.chmod(0o600)
        load = lambda bot=BOT: config.load(bot, root=settings, webhook_root=webhook,
                                          port=19000, owner=os.geteuid())
        result = load()
        assert result['botId'] == BOT and result['script'] == 'index.php'
        assert result['secretToken'] == 'receiver-secret' and result['queryParams'] == data['queryParams']
        rejected(lambda: load(PEER))
        path.chmod(0o644)
        rejected(load)
        path.chmod(0o600)
        for field, value in [('botId', PEER), ('script', '../index.php'), ('host', 'bad host'),
                             ('remoteAddress', 'example.test'), ('queryParams', {'secret': 'x' * 5000})]:
            altered = dict(data)
            altered[field] = value
            path.write_text(json.dumps(altered))
            rejected(load)
        path.write_text(json.dumps(data))
        hook_data['target'] = f'http://127.0.0.1:19000/{PEER}'
        hook.write_text(json.dumps(hook_data))
        rejected(load)
        hook_data['target'] = f'http://127.0.0.1:19000/{BOT}'
        hook_data.pop('secretToken')
        hook.write_text(json.dumps(hook_data))
        rejected(load)
        hook_data['secretToken'] = 'receiver-secret'
        hook.write_text(json.dumps(hook_data))
        path.unlink()
        path.symlink_to(hook)
        rejected(load)
    print('protected delivery configuration, receiver pairing and peer isolation passed')


if __name__ == '__main__':
    run()
