#!/usr/bin/env python3
"""Exercise stopped-bot inbox snapshots with real lifecycle and intake locks."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile

from t4panel_update_intake import lock as intake_lock, set_paused
from t4panel_update_snapshot import export
from t4panel_update_store import UpdateStore

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def rejected(callback, exception):
    try:
        callback()
    except exception:
        return
    raise AssertionError('unsafe update snapshot was accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-snapshot-') as name:
        root = Path(name)
        manager, readiness, _runtime, _locks = FIXTURE.fixture(root)
        inbox, output = root / 'inbox', root / 'output'
        inbox.mkdir(mode=0o700)
        output.mkdir(mode=0o700)
        for bot in (BOT, PEER):
            UpdateStore.provision(bot, inbox, owner=os.geteuid())
        store = UpdateStore(BOT, inbox, owner=os.geteuid(), clock=lambda: 100)
        peer = UpdateStore(PEER, inbox, owner=os.geteuid())
        try:
            store.enqueue({'update_id': 10, 'message': {'text': 'fixture'}})
            peer.enqueue({'update_id': 11})
            lease, _rows = store.claim(limit=1)
            assert store.mark_started(lease, 10) and store.mark_uncertain(lease, 10)
            manager.start(BOT, timeout=0)
            rejected(lambda: export(store, manager, output), RuntimeError)
            manager.stop(BOT, timeout=0)
            rejected(lambda: export(store, manager, output), RuntimeError)
            assert set_paused(BOT, inbox, True, owner=os.geteuid())
            with intake_lock(BOT, inbox, exclusive=False, owner=os.geteuid()):
                rejected(lambda: export(store, manager, output), BlockingIOError)
            result = export(store, manager, output)
            snapshot = Path(result['path'])
            assert result['botId'] == BOT and result['total'] == 1 and result['leased'] == 1
            manifest = json.loads((snapshot / 'manifest.json').read_text())
            database = snapshot / f'updates-{BOT}.sqlite3'
            assert manifest['sha256'] == hashlib.sha256(database.read_bytes()).hexdigest()
            recovered = UpdateStore(BOT, snapshot, owner=os.geteuid(), clock=lambda: 100)
            try:
                assert recovered.stats() == store.stats()
                assert recovered.uncertain() == store.uncertain()
                assert not recovered.enqueue({'update_id': 10, 'message': {'text': 'fixture'}})
            finally:
                recovered.close()
            assert peer.stats()['total'] == 1 and readiness.enabled(PEER)
        finally:
            store.close()
            peer.close()
    print('stopped and paused inbox snapshot, integrity and peer isolation passed')


if __name__ == '__main__':
    run()
