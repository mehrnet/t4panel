#!/usr/bin/env python3
"""Check isolated bot-scoped webhook configuration validation."""
import json
import os
from pathlib import Path
import tempfile

import t4panel_webhook_config as config

BOT = '12345'
TOKEN = BOT + ':' + 'A' * 24


def rejected(callback):
    try:
        callback()
    except (ValueError, OSError) as error:
        assert TOKEN not in str(error)
        return
    raise AssertionError('unsafe webhook configuration was accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-webhook-') as name:
        root = Path(name)
        path = root / (BOT + '.json')
        data = {'schema': 1, 'botId': BOT, 'token': TOKEN, 'target': 'http://127.0.0.1:8080/hook',
                'apiHost': '127.0.0.1', 'apiPort': 48081, 'allowedUpdates': ['message']}
        path.write_text(json.dumps(data))
        path.chmod(0o600)
        owner = os.geteuid()
        client, target, secret, updates = config.load(BOT, root=root, owner=owner)
        assert client is not None and target == data['target'] and secret is None and updates == ['message']
        rejected(lambda: config.load('../12345', root=root, owner=owner))
        rejected(lambda: config.load('99999', root=root, owner=owner))
        path.chmod(0o644)
        rejected(lambda: config.load(BOT, root=root, owner=owner))
        path.chmod(0o600)
        root.chmod(0o755)
        rejected(lambda: config.load(BOT, root=root, owner=owner))
        root.chmod(0o700)
        for field, value in [('botId', '99999'), ('apiHost', 'example.com'),
                             ('target', 'http://example.com:8080/hook'), ('apiPort', True),
                             ('allowedUpdates', ['message', 'message'])]:
            bad = dict(data)
            bad[field] = value
            path.write_text(json.dumps(bad))
            rejected(lambda: config.load(BOT, root=root, owner=owner))
        path.write_text('{"schema":1,"schema":1}')
        rejected(lambda: config.load(BOT, root=root, owner=owner))
        path.write_text('x' * (config.MAX_BYTES + 1))
        rejected(lambda: config.load(BOT, root=root, owner=owner))
        path.unlink()
        other = root / 'other'
        other.write_text(json.dumps(data))
        other.chmod(0o600)
        path.symlink_to(other)
        rejected(lambda: config.load(BOT, root=root, owner=owner))
        path.unlink()
        os.link(other, path)
        rejected(lambda: config.load(BOT, root=root, owner=owner))
    print('bot-scoped local webhook configuration checks passed')


if __name__ == '__main__':
    run()
