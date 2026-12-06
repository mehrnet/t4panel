#!/usr/bin/env python3
"""Exercise conservative legacy inbox import on disposable target state."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from t4panel_legacy_inbox_auth import sign_snapshot
from t4panel_legacy_inbox_import import import_fenced
import t4panel_legacy_inbox_apply as importer
from t4panel_migration_fence import protect
from t4panel_update_intake import set_paused
import t4panel_update_receipts as receipts
from t4panel_update_resolution import resolve
from t4panel_update_store import InboxError, RECEIPT_RETENTION, UpdateStore

BOT, PEER = '8863203143', '8973044179'
OPERATION, KEY, EPOCH = 'a' * 32, b'k' * 32, 2
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
LIFECYCLE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LIFECYCLE)


def rejects(callback, expected):
    try:
        callback()
    except expected:
        return
    raise AssertionError('unsafe legacy inbox operation was accepted')


def setup(root, bot=BOT):
    root.mkdir(mode=0o700)
    control, inbox, snapshot = (root / part for part in ('control', 'inbox', 'snapshot'))
    for directory in (control, inbox, snapshot):
        directory.mkdir(mode=0o700)
    for name in ('pending', 'done'):
        (snapshot / name).mkdir(mode=0o700)
    manager, _routes, _runtime, _locks = LIFECYCLE.fixture(control)
    UpdateStore.provision(bot, inbox, owner=0)
    store = UpdateStore(bot, inbox, owner=0, clock=lambda: 100)
    return manager, store, snapshot


def write(path, content):
    path.write_bytes(content)
    path.chmod(0o600)


def updates(snapshot):
    write(snapshot / 'pending' / '1.json', b'{"update_id":1,"message":{"text":"one"}}\n')
    write(snapshot / 'pending' / '2.json', b'{"update_id":2,"message":{"text":"two"}}\n')
    write(snapshot / 'done' / '2', b'2026-01-01T00:00:00Z\n')
    write(snapshot / 'done' / '3', b'2026-01-01T00:00:00Z\n')


def fence(manager, store):
    manager.stop(store.bot, timeout=0)
    set_paused(store.bot, store.root, True, owner=0)
    protect(manager, store.bot, EPOCH, OPERATION)


def signed(bot, snapshot):
    return sign_snapshot(bot, OPERATION, EPOCH, KEY, snapshot)['tag']


def do_import(manager, store, snapshot, tag):
    return import_fenced(store, manager, OPERATION, EPOCH, KEY, tag, snapshot)


def test_import(root):
    manager, store, snapshot = setup(root / 'import')
    try:
        updates(snapshot)
        tag = signed(BOT, snapshot)
        rejects(lambda: do_import(manager, store, snapshot, tag), RuntimeError)
        fence(manager, store)
        result = do_import(manager, store, snapshot, tag)
        assert result == {'pending': 2, 'unverifiedDone': 1, 'overlap': 1, 'fallbackDone': 0, 'alreadyApplied': False,
                          'botId': BOT, 'operationId': OPERATION, 'executionDrained': 'unknown',
                          'safeToActivate': False}
        assert [row['updateId'] for row in store.uncertain()] == [1, 2]
        assert store.claim()[1] == []
        assert store.db.execute('SELECT payload_hash FROM receipts WHERE update_id=3').fetchone()[0] is None
        rejects(lambda: store.enqueue({'update_id': 3}), InboxError)
        assert not store.enqueue({'update_id': 1, 'message': {'text': 'one'}})
        rejects(lambda: store.enqueue({'update_id': 1, 'message': {'text': 'different'}}), InboxError)
        assert do_import(manager, store, snapshot, tag)['alreadyApplied']
        rejects(lambda: resolve(store, manager, 1, 'retry'), RuntimeError)
        rejects(lambda: manager.start(BOT, timeout=0), RuntimeError)
        _test_unknown_receipt_retention(store)
        write(snapshot / 'pending' / '1.json', b'{"update_id":1,"changed":true}')
        rejects(lambda: do_import(manager, store, snapshot, tag), ValueError)
        changed_tag = signed(BOT, snapshot)
        rejects(lambda: do_import(manager, store, snapshot, changed_tag), ValueError)
        assert [row['updateId'] for row in store.uncertain()] == [1, 2]
    finally:
        store.close()


def _test_unknown_receipt_retention(store):
    store.db.execute('INSERT INTO receipts(update_id,completed_at,payload_hash) VALUES(4,0,?)', ('f' * 64,))
    store.db.execute('BEGIN IMMEDIATE')
    try:
        receipts.complete(store.db, 'a' * 32, [999], 100 + RECEIPT_RETENTION + 1, RECEIPT_RETENTION)
        store.db.execute('COMMIT')
    except BaseException:
        store.db.execute('ROLLBACK')
        raise
    assert store.db.execute('SELECT payload_hash FROM receipts WHERE update_id=3').fetchone()[0] is None
    assert store.db.execute('SELECT 1 FROM receipts WHERE update_id=4').fetchone() is None


def test_rollback(root):
    manager, store, snapshot = setup(root / 'rollback', PEER)
    try:
        updates(snapshot)
        tag = signed(PEER, snapshot)
        fence(manager, store)
        original = importer.read_pending
        def interrupted(path, update_id, owner):
            if update_id == 2:
                raise OSError('synthetic interruption')
            return original(path, update_id, owner)
        with patch.object(importer, 'read_pending', side_effect=interrupted):
            rejects(lambda: do_import(manager, store, snapshot, tag), OSError)
        assert store.stats() == {'total': 0, 'queued': 0, 'leased': 0}
        assert store.db.execute('SELECT COUNT(*) FROM receipts').fetchone()[0] == 0
        with patch.object(importer, 'scan', return_value={'digest': '0' * 64}):
            rejects(lambda: do_import(manager, store, snapshot, tag), ValueError)
        assert store.stats()['total'] == 0
        assert do_import(manager, store, snapshot, tag)['pending'] == 2
    finally:
        store.close()


def test_conflicting_target(root):
    manager, store, snapshot = setup(root / 'nonempty')
    try:
        updates(snapshot)
        tag = signed(BOT, snapshot)
        store.enqueue({'update_id': 99})
        fence(manager, store)
        rejects(lambda: do_import(manager, store, snapshot, tag), ValueError)
        assert store.stats() == {'total': 1, 'queued': 1, 'leased': 0}
        assert store.db.execute('SELECT COUNT(*) FROM receipts').fetchone()[0] == 0
    finally:
        store.close()


def test_cross_bot_authentication(root):
    manager, store, snapshot = setup(root / 'cross-bot', PEER)
    try:
        updates(snapshot)
        source_tag = signed(BOT, snapshot)
        fence(manager, store)
        rejects(lambda: do_import(manager, store, snapshot, source_tag), ValueError)
        assert store.stats()['total'] == 0
        assert do_import(manager, store, snapshot, signed(PEER, snapshot))['pending'] == 2
    finally:
        store.close()


def test_peer_independence(root):
    manager, store, snapshot = setup(root / 'peer')
    UpdateStore.provision(PEER, store.root, owner=0)
    peer = UpdateStore(PEER, store.root, owner=0, clock=lambda: 100)
    try:
        updates(snapshot)
        tag = signed(BOT, snapshot)
        assert peer.enqueue({'update_id': 9})
        manager.start(PEER, timeout=0)
        fence(manager, store)
        assert do_import(manager, store, snapshot, tag)['pending'] == 2
        assert peer.stats() == {'total': 1, 'queued': 1, 'leased': 0}
        assert peer.claim()[1][0][0] == 9 and manager.state(PEER)['state'] == 'running'
    finally:
        peer.close()
        store.close()


def test_process_crashes(root):
    manager, store, snapshot = setup(root / 'process-crash')
    updates(snapshot)
    tag = signed(BOT, snapshot)
    fence(manager, store)
    inbox = store.root
    store.close()
    worker = Path(__file__).with_name('test-legacy-inbox-crash-worker.py')
    def crash(mode):
        return subprocess.run([sys.executable, str(worker), BOT, str(inbox), str(snapshot), tag, mode],
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30, check=False)
    result = crash('before')
    assert result.returncode == 73, result.stderr.decode(errors='replace')
    store = UpdateStore(BOT, inbox, owner=0, clock=lambda: 100)
    try:
        assert store.stats()['total'] == 0
        assert store.db.execute('SELECT COUNT(*) FROM receipts').fetchone()[0] == 0
    finally:
        store.close()
    result = crash('after')
    assert result.returncode == 74, result.stderr.decode(errors='replace')
    store = UpdateStore(BOT, inbox, owner=0, clock=lambda: 100)
    try:
        assert [row['updateId'] for row in store.uncertain()] == [1, 2]
        assert do_import(manager, store, snapshot, tag)['alreadyApplied']
        assert store.stats()['total'] == 2
    finally:
        store.close()


def run():
    if os.geteuid() != 0:
        raise RuntimeError('legacy inbox fixture requires a disposable root runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-legacy-inbox-') as name:
        root = Path(name)
        test_import(root)
        test_rollback(root)
        test_conflicting_target(root)
        test_cross_bot_authentication(root)
        test_peer_independence(root)
        test_process_crashes(root)
    print('legacy pending updates remain uncertain and completed IDs remain guarded')


if __name__ == '__main__':
    run()
