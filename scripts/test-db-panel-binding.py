#!/usr/bin/env python3
"""Exercise bot-scoped registry binding checks without exposing credentials."""
import json
import os
from pathlib import Path
import tempfile

import t4panel_db_account_fence as fence
from t4panel_db_panel_binding import BoundPanel
from db_account_fence_test_support import BOT, PEER, generated, reject


def write(path, value):
    path.write_text(json.dumps(value, separators=(',', ':')))
    path.chmod(0o640)


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('this fixture requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-panel-binding-') as name:
        root = Path(name); path = root / 'databases.json'
        accounts = generated(BOT)
        panel = accounts[0]
        first = {'botId': BOT, 'socket': str(root / 'db.sock'), 'database': 'bot_a',
                 'username': panel['username'], 'password': panel['password'], 'writable': True}
        peer = {'botId': PEER, 'socket': str(root / 'db.sock'), 'database': 'bot_b',
                'username': 'peer', 'password': 'fixture', 'writable': True}
        value = {'schema': 1, 'bindings': [first, peer]}
        write(path, value)
        guard = BoundPanel(BOT, path, first['socket'], 'bot_a', accounts)
        guard.verify()
        alias = [{**accounts[0], 'username': 'legacy_panel_account'}, accounts[1]]
        reject(lambda: fence.checked_accounts(BOT, alias))
        assert fence.checked_accounts(BOT, alias, registered_panel=True) == alias
        reject(lambda: fence.checked_accounts(BOT, [{**alias[0], 'username': 'root'}, alias[1]], registered_panel=True))
        reject(lambda: BoundPanel(PEER, path, first['socket'], 'bot_a', accounts))
        reject(lambda: BoundPanel(BOT, path, first['socket'], 'bot_b', accounts))
        other = {**peer, 'database': 'bot_c'}
        write(path, {'schema': 1, 'bindings': [first, other]})
        guard.verify()
        write(path, {'schema': 1, 'bindings': [{**first, 'password': 'changed'}, peer]})
        reject(guard.verify)
        duplicate = {**peer, 'socket': str(root / 'other.sock'), 'username': panel['username']}
        write(path, {'schema': 1, 'bindings': [first, duplicate]})
        reject(guard.verify)
        duplicate['username'] = accounts[1]['username']
        write(path, {'schema': 1, 'bindings': [first, duplicate]})
        reject(guard.verify)
        write(path, value)
        path.chmod(0o644)
        reject(guard.verify)
        path.chmod(0o640)
        saved = root / 'saved.json'; path.rename(saved); path.symlink_to(saved)
        reject(guard.verify)
    print('panel binding identity, peer isolation and protected registry checks passed')


if __name__ == '__main__':
    main()
