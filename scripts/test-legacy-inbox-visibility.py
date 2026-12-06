#!/usr/bin/env python3
"""Expose unverifiable completion markers without disclosing update payloads."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile

from t4panel_update_admin import execute
from t4panel_update_store import UpdateStore

SPEC = importlib.util.spec_from_file_location('legacy_fixture', Path(__file__).with_name('test-legacy-inbox-import.py'))
FILES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FILES)


def add_uncertain(store, values):
    db = store.db
    db.execute('BEGIN IMMEDIATE')
    try:
        for update_id in values:
            lease = f'{update_id:032x}'
            db.execute("INSERT INTO updates(update_id,payload,state,lease_id,lease_until,received_at) "
                       "VALUES(?,?,'leased',?,0,100)", (update_id, json.dumps({'update_id': update_id}), lease))
            db.execute('INSERT INTO update_attempts(update_id,lease_id,started_at) VALUES(?,?,100)',
                       (update_id, lease))
        db.execute('COMMIT')
    except BaseException:
        db.execute('ROLLBACK')
        raise


def run():
    if os.geteuid() != 0:
        raise RuntimeError('legacy inbox visibility fixture requires a disposable root runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-legacy-visible-') as name:
        root = Path(name)
        manager, store, snapshot = FILES.setup(root / 'target')
        peer = None
        try:
            FILES.updates(snapshot)
            FILES.fence(manager, store)
            FILES.do_import(manager, store, snapshot, FILES.signed(FILES.BOT, snapshot))
            UpdateStore.provision(FILES.PEER, store.root, owner=0)
            peer = UpdateStore(FILES.PEER, store.root, owner=0)
            status = execute(FILES.BOT, 'status', manager, root=store.root, status_root=root / 'missing')
            assert status['inbox']['uncertain'] == 2 and status['inbox']['unverifiedReceipts'] == 1
            data = execute(FILES.BOT, 'list', manager, root=store.root)
            assert [item['updateId'] for item in data['uncertain']] == ['1', '2']
            assert data['unverifiedReceipts'] == [{'updateId': '3', 'completedAt': 100}]
            assert 'message' not in str(data) and 'one' not in str(data)
            other = execute(FILES.PEER, 'list', manager, root=store.root)
            assert other['uncertain'] == [] and other['unverifiedReceipts'] == []
            add_uncertain(store, range(4, 102))
            limited = execute(FILES.BOT, 'list', manager, root=store.root)
            assert len(limited['uncertain']) == 100 and limited['unverifiedReceipts'] == []
            assert execute(FILES.BOT, 'status', manager, root=store.root)['inbox']['unverifiedReceipts'] == 1
        finally:
            if peer is not None:
                peer.close()
            store.close()
    print('legacy receipt visibility is bot-scoped, bounded and excludes payloads')


if __name__ == '__main__':
    run()
