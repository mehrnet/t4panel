#!/usr/bin/env python3
"""Exercise durable quarantine and owner review of legacy redeliveries."""
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from unittest.mock import patch

import t4panel_update_ingress as ingress
from t4panel_update_admin import execute
from t4panel_update_compare import fingerprint, preserves
from t4panel_update_resolution import resolve
from t4panel_update_store import InboxError, UpdateStore

SPEC = importlib.util.spec_from_file_location('legacy_fixture', Path(__file__).with_name('test-legacy-inbox-import.py'))
FILES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FILES)
PAYLOAD = {'update_id': 3, 'message': {'text': 'synthetic'}}


def imported(root):
    manager, store, snapshot = FILES.setup(root)
    FILES.updates(snapshot)
    FILES.fence(manager, store)
    FILES.do_import(manager, store, snapshot, FILES.signed(FILES.BOT, snapshot))
    return manager, store


def assert_original(store):
    assert store.db.execute('SELECT payload_hash FROM receipts WHERE update_id=3').fetchone()[0] is None
    assert store.db.execute('SELECT 1 FROM updates WHERE update_id=3').fetchone() is None
    assert [item['updateId'] for item in store.uncertain()] == [1, 2]


def test_quotas_and_rollback(root):
    _manager, store = imported(root / 'limits')
    try:
        used = store.db.execute('SELECT payload_bytes FROM inbox_usage').fetchone()[0]
        for setting, value in (('MAX_ROWS', 2), ('MAX_BYTES', used)):
            with patch('t4panel_update_store.' + setting, value):
                FILES.rejects(lambda: store.enqueue(PAYLOAD, quarantine_legacy=True), InboxError)
            assert_original(store)
        store.db.execute("CREATE TRIGGER broken_redelivery BEFORE INSERT ON update_attempts "
                         "WHEN NEW.update_id=3 BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
        FILES.rejects(lambda: store.enqueue(PAYLOAD, quarantine_legacy=True), sqlite3.IntegrityError)
        assert_original(store)
        assert store.db.execute("SELECT 1 FROM sqlite_master WHERE name='legacy_inbox_redeliveries'").fetchone() is None
        store.db.execute('DROP TRIGGER broken_redelivery')
    finally:
        store.close()


def crash(bot, inbox, point):
    command = [sys.executable, str(Path(__file__).with_name('test-legacy-inbox-redelivery-crash.py')),
               bot, str(inbox), point]
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, check=False)
    assert result.returncode == (79 if point == 'before' else 80), result.stderr.decode()


def check_rollback(store):
    target = sqlite3.connect(':memory:', isolation_level=None)
    store.db.backup(target)
    try:
        assert fingerprint(store.db) == fingerprint(target) and preserves(store.db, target)
        target.execute('BEGIN')
        target.execute('DELETE FROM legacy_inbox_redeliveries WHERE update_id=3')
        assert not preserves(store.db, target)
        target.execute('ROLLBACK')
        target.execute("UPDATE legacy_inbox_redeliveries SET payload_hash='changed' WHERE update_id=3")
        assert not preserves(store.db, target)
    finally:
        target.close()


def check_owner(manager, store):
    items = execute(FILES.BOT, 'list', manager, root=store.root)['uncertain']
    item = next(item for item in items if item['updateId'] == '3')
    assert item['legacyRedelivery'] is True and 'message' not in str(item)
    FILES.rejects(lambda: resolve(store, manager, 3, 'acknowledge'), RuntimeError)
    (manager.state_root / (FILES.BOT + '.migration-fence')).unlink()
    assert resolve(store, manager, 3, 'acknowledge')['decision'] == 'acknowledge'
    assert not store.enqueue(PAYLOAD)
    FILES.rejects(lambda: store.enqueue({'update_id': 3, 'changed': True}), InboxError)
    store.db.execute('INSERT INTO receipts(update_id,completed_at,payload_hash) VALUES(4,100,NULL)')
    assert store.enqueue({'update_id': 4}, quarantine_legacy=True)
    assert resolve(store, manager, 4, 'retry')['decision'] == 'retry'
    assert store.db.execute('SELECT state FROM updates WHERE update_id=4').fetchone()[0] == 'queued'
    assert store.db.execute('SELECT COUNT(*) FROM legacy_inbox_redeliveries').fetchone()[0] == 2


def test_crashes_and_review(root):
    manager, store = imported(root / 'review')
    inbox = store.root
    store.close()
    crash(FILES.BOT, inbox, 'before')
    store = UpdateStore(FILES.BOT, inbox, owner=0, clock=lambda: 100)
    assert_original(store)
    store.close()
    crash(FILES.BOT, inbox, 'after')
    store = UpdateStore(FILES.BOT, inbox, owner=0, clock=lambda: 100)
    peer = None
    try:
        assert not store.enqueue(PAYLOAD)
        FILES.rejects(lambda: store.enqueue({'update_id': 3, 'changed': True}), InboxError)
        assert [item['updateId'] for item in store.uncertain()] == [1, 2, 3]
        assert store.claim()[1] == []
        UpdateStore.provision(FILES.PEER, inbox, owner=0)
        peer = UpdateStore(FILES.PEER, inbox, owner=0)
        assert peer.enqueue(PAYLOAD) and peer.uncertain() == []
        check_rollback(store)
        check_owner(manager, store)
        assert peer.stats()['queued'] == 1
    finally:
        store.close()
        if peer is not None:
            peer.close()


def test_ingress(root):
    _manager, store = imported(root / 'ingress')
    config = root / 'config'
    config.mkdir(mode=0o700)
    secret = 'synthetic-secret'
    path = config / (FILES.BOT + '.json')
    path.write_text(json.dumps({'schema': 1, 'botId': FILES.BOT, 'token': FILES.BOT + ':' + 'A' * 24,
                                'target': 'http://127.0.0.1:19000/webhook', 'apiHost': '127.0.0.1',
                                'apiPort': 48081, 'secretToken': secret}))
    path.chmod(0o600)
    body = json.dumps(PAYLOAD).encode()
    try:
        accept = lambda key, data: ingress.accept(FILES.BOT, key, data, config_root=config, inbox_root=store.root)
        assert accept('wrong-secret', body) == 403
        assert_original(store)
        assert accept(secret, body) == 200 and accept(secret, body) == 200
        assert accept(secret, b'{"update_id":3,"changed":true}') == 503
        assert store.db.execute('SELECT state FROM updates WHERE update_id=3').fetchone()[0] == 'leased'
    finally:
        store.close()


def run():
    if os.geteuid() != 0:
        raise RuntimeError('legacy redelivery fixture requires a disposable root runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-redelivery-') as name:
        root = Path(name)
        test_quotas_and_rollback(root)
        test_crashes_and_review(root)
        test_ingress(root)
    print('legacy redeliveries are authenticated, durable, bounded and held for owner review')


if __name__ == '__main__':
    run()
