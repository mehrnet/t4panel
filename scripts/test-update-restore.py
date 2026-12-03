#!/usr/bin/env python3
"""Exercise offline inbox snapshot restore and interruption fencing."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from t4panel_update_intake import set_paused
from t4panel_update_restore import inspect, restore
from t4panel_update_snapshot_auth import authenticate, signature
from t4panel_update_transfer_ledger import restore_once
from t4panel_update_transfer_reconcile import reconcile
from t4panel_update_snapshot import _write as snapshot_write
from t4panel_update_snapshot import export
from t4panel_update_store import UpdateStore

BOT = '8863203143'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def rejected(callback, exception):
    try:
        callback()
    except exception:
        return
    raise AssertionError('unsafe update restore was accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-inbox-restore-') as name:
        root = Path(name)
        manager, _readiness, _runtime, _locks = FIXTURE.fixture(root)
        source, snapshots, destination, interrupted, ledger, recovered_target, recovery_ledger = (root / part for part in
            ('source', 'snapshots', 'destination', 'interrupted', 'ledger', 'recovered-target', 'recovery-ledger'))
        for directory in (source, snapshots, destination, interrupted, ledger, recovered_target, recovery_ledger):
            directory.mkdir(mode=0o700)
        UpdateStore.provision(BOT, source, owner=os.geteuid())
        store = UpdateStore(BOT, source, owner=os.geteuid(), clock=lambda: 100)
        try:
            store.enqueue({'update_id': 10, 'message': {'text': 'fixture'}})
            lease, _rows = store.claim(limit=1)
            assert store.mark_started(lease, 10) and store.mark_uncertain(lease, 10)
            manager.stop(BOT, timeout=0)
            set_paused(BOT, source, True, owner=os.geteuid())
            snapshot = Path(export(store, manager, snapshots)['path'])
            rejected(lambda: restore(BOT, snapshot, destination, manager), RuntimeError)
            set_paused(BOT, destination, True, owner=os.geteuid())
            manifest_path = snapshot / 'manifest.json'
            original = manifest_path.read_bytes()
            manifest = json.loads(original)
            manifest['sha256'] = '0' * 64
            manifest_path.write_text(json.dumps(manifest))
            rejected(lambda: inspect(BOT, snapshot, owner=os.geteuid()), ValueError)
            manifest_path.write_bytes(original)
            key, transfer = b'k' * 32, 'a' * 32
            tag = signature(BOT, snapshot, transfer, key, owner=os.geteuid())
            rejected(lambda: authenticate(BOT, snapshot, 'b' * 32, key, tag, owner=os.geteuid()), ValueError)
            rejected(lambda: authenticate(BOT, snapshot, transfer, b'z' * 32, tag, owner=os.geteuid()), ValueError)
            result = restore_once(BOT, snapshot, destination, manager, transfer, key, tag, ledger)
            assert result == {'botId': BOT, 'restored': True, 'total': 1}
            recovered = UpdateStore(BOT, destination, owner=os.geteuid(), clock=lambda: 100)
            try:
                assert recovered.stats() == store.stats() and recovered.uncertain() == store.uncertain()
            finally:
                recovered.close()
            rejected(lambda: restore(BOT, snapshot, destination, manager), FileExistsError)
            set_paused(BOT, interrupted, True, owner=os.geteuid())
            rejected(lambda: restore_once(BOT, snapshot, interrupted, manager, transfer, key, tag, ledger), FileExistsError)
            next_id = 'e' * 32
            next_tag = signature(BOT, snapshot, next_id, key, owner=os.geteuid())
            with patch('t4panel_update_transfer_ledger._sync', side_effect=OSError('ledger sync failed')):
                rejected(lambda: restore_once(BOT, snapshot, interrupted, manager, next_id,
                                              key, next_tag, ledger), OSError)
            assert not (ledger / f'{BOT}-{next_id}.pending').exists()
            failed_transfer = 'c' * 32
            failed_tag = signature(BOT, snapshot, failed_transfer, key, owner=os.geteuid())
            with patch('t4panel_update_restore.publish', side_effect=OSError('interrupted')):
                rejected(lambda: restore_once(BOT, snapshot, interrupted, manager, failed_transfer,
                                              key, failed_tag, ledger), OSError)
            rejected(lambda: UpdateStore(BOT, interrupted, owner=os.geteuid()), OSError)
            rejected(lambda: restore(BOT, snapshot, interrupted, manager), FileExistsError)
            rejected(lambda: restore_once(BOT, snapshot, interrupted, manager, failed_transfer,
                                          key, failed_tag, ledger), RuntimeError)
            assert (ledger / f'{BOT}-{failed_transfer}.pending').exists()
            set_paused(BOT, recovered_target, True, owner=os.geteuid())
            recover_id = 'd' * 32
            recover_tag = signature(BOT, snapshot, recover_id, key, owner=os.geteuid())
            rejected(lambda: restore_once(BOT, snapshot, recovered_target, manager, recover_id,
                                          key, recover_tag, ledger), RuntimeError)
            def interrupted_record(path, content):
                if path.name.endswith('.complete'):
                    raise OSError('simulated lost completion record')
                return snapshot_write(path, content)
            with patch('t4panel_update_transfer_ledger._write', side_effect=interrupted_record):
                rejected(lambda: restore_once(BOT, snapshot, recovered_target, manager, recover_id,
                                              key, recover_tag, recovery_ledger), OSError)
            assert reconcile(BOT, snapshot, recovered_target, manager, recover_id, key, recover_tag, recovery_ledger) == {
                'botId': BOT, 'transferId': recover_id, 'reconciled': True}
            rejected(lambda: reconcile(BOT, snapshot, recovered_target, manager, recover_id,
                                       key, recover_tag, recovery_ledger), FileExistsError)
        finally:
            store.close()
    print('offline inbox restore, corruption rejection and interrupted restore fencing passed')


if __name__ == '__main__':
    run()
