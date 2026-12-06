#!/usr/bin/env python3
"""Preserve opaque Botsaz completion markers without inventing update IDs."""
import base64
import importlib.util
import os
from pathlib import Path
import sqlite3
import tempfile

from t4panel_legacy_inbox_scan import scan
from t4panel_update_admin import execute
from t4panel_update_compare import fingerprint, preserves
from t4panel_update_store import UpdateStore

SPEC = importlib.util.spec_from_file_location('legacy_fixture', Path(__file__).with_name('test-legacy-inbox-import.py'))
FILES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FILES)
MARKER = 'sha256-' + 'e' * 32
BODY = b'synthetic legacy completion\n'


def copy_database(source):
    target = sqlite3.connect(':memory:', isolation_level=None)
    source.backup(target)
    return target


def test_fallback(root):
    manager, store, snapshot = FILES.setup(root / 'fallback')
    peer = None
    try:
        FILES.write(snapshot / 'done' / MARKER, BODY)
        observed = scan(snapshot)
        assert observed['done'] == [] and len(observed['fallbackDone']) == 1
        FILES.fence(manager, store)
        tag = FILES.signed(FILES.BOT, snapshot)
        result = FILES.do_import(manager, store, snapshot, tag)
        assert result['fallbackDone'] == 1 and result['unverifiedDone'] == 0
        assert result['pending'] == 0 and result['executionDrained'] == 'unknown'
        row = store.db.execute('SELECT marker_name,marker_base64 FROM legacy_inbox_fallback_receipts').fetchone()
        assert row[0] == MARKER and base64.b64decode(row[1], validate=True) == BODY
        assert execute(FILES.BOT, 'status', manager, root=store.root)['inbox']['legacyFallbacks'] == 1
        assert FILES.do_import(manager, store, snapshot, tag)['alreadyApplied']
        store.db.execute('INSERT INTO legacy_inbox_fallback_receipts VALUES(?,?,?)',
                         ('sha256-' + 'f' * 32, 'f' * 32, 'eA=='))
        FILES.rejects(lambda: FILES.do_import(manager, store, snapshot, tag), ValueError)
        store.db.execute('DELETE FROM legacy_inbox_fallback_receipts WHERE marker_name=?', ('sha256-' + 'f' * 32,))
        UpdateStore.provision(FILES.PEER, store.root, owner=0)
        peer = UpdateStore(FILES.PEER, store.root, owner=0)
        assert execute(FILES.PEER, 'status', manager, root=store.root)['inbox']['legacyFallbacks'] == 0
        target = copy_database(store.db)
        try:
            assert fingerprint(store.db) == fingerprint(target) and preserves(store.db, target)
            target.execute("UPDATE legacy_inbox_fallback_receipts SET marker_base64='dGFtcGVyZWQ='")
            assert not preserves(store.db, target)
        finally:
            target.close()
        store.db.execute("UPDATE legacy_inbox_fallback_receipts SET marker_base64='dGFtcGVyZWQ='")
        FILES.rejects(lambda: FILES.do_import(manager, store, snapshot, tag), ValueError)
    finally:
        store.close()
        if peer is not None:
            peer.close()


def test_rejections(root):
    _manager, store, snapshot = FILES.setup(root / 'reject')
    try:
        done, pending = snapshot / 'done', snapshot / 'pending'
        for directory, name in ((done, 'sha256-' + 'e' * 31), (done, 'sha256-' + 'E' * 32),
                                (pending, MARKER + '.json'), (done, 'sha256-' + 'e' * 33),
                                (pending, '0001.json'), (done, '1' * 21)):
            path = directory / name
            FILES.write(path, BODY)
            FILES.rejects(lambda: scan(snapshot), ValueError)
            path.unlink()
        path = done / MARKER
        FILES.write(path, b'x' * 4097)
        FILES.rejects(lambda: scan(snapshot), ValueError)
        path.unlink()
        path.symlink_to(done)
        FILES.rejects(lambda: scan(snapshot), OSError)
    finally:
        store.close()


def test_legacy_numeric_names(root):
    manager, store, snapshot = FILES.setup(root / 'numeric')
    names = ('0001', '9223372036854775808', '99999999999999999999')
    try:
        for name in names:
            FILES.write(snapshot / 'done' / name, BODY)
        assert len(scan(snapshot)['fallbackDone']) == len(names)
        FILES.fence(manager, store)
        result = FILES.do_import(manager, store, snapshot, FILES.signed(FILES.BOT, snapshot))
        assert result['fallbackDone'] == len(names) and result['unverifiedDone'] == 0
        rows = store.db.execute('SELECT marker_name FROM legacy_inbox_fallback_receipts ORDER BY marker_name')
        assert [row[0] for row in rows] == list(names)
    finally:
        store.close()


def run():
    if os.geteuid() != 0:
        raise RuntimeError('fallback marker fixture requires a disposable root runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-legacy-fallback-') as name:
        root = Path(name)
        test_fallback(root)
        test_rejections(root)
        test_legacy_numeric_names(root)
    print('opaque legacy completion markers survive import and rollback comparison')


if __name__ == '__main__':
    run()
