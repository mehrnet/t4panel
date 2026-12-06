#!/usr/bin/env python3
"""Keep imported uncertainty and idempotence records through rollback comparison."""
import importlib.util
import os
from pathlib import Path
import sqlite3
import tempfile

from t4panel_update_compare import fingerprint, preserves

SPEC = importlib.util.spec_from_file_location('legacy_fixture', Path(__file__).with_name('test-legacy-inbox-import.py'))
FILES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FILES)


def copy_database(source):
    target = sqlite3.connect(':memory:', isolation_level=None)
    source.backup(target)
    return target


def test_legacy_and_attempt_history(root):
    manager, store, snapshot = FILES.setup(root / 'pending')
    try:
        FILES.write(snapshot / 'pending' / '1.json', b'{"update_id":1}')
        FILES.fence(manager, store)
        FILES.do_import(manager, store, snapshot, FILES.signed(FILES.BOT, snapshot))
        target = copy_database(store.db)
        try:
            assert fingerprint(store.db) == fingerprint(target)
            assert preserves(store.db, target)
            target.execute('BEGIN')
            target.execute('DELETE FROM update_attempts WHERE update_id=1')
            target.execute("UPDATE updates SET state='queued',lease_id=NULL,lease_until=NULL WHERE update_id=1")
            assert not preserves(store.db, target)
            target.execute('ROLLBACK')
            target.execute('BEGIN')
            target.execute('DELETE FROM legacy_inbox_imports')
            assert not preserves(store.db, target)
            target.execute('ROLLBACK')
            target.execute('DROP TABLE legacy_inbox_imports')
            assert not preserves(store.db, target)
        finally:
            target.close()
    finally:
        store.close()


def test_unverified_completion_blocks_rollback(root):
    manager, store, snapshot = FILES.setup(root / 'unverified')
    try:
        FILES.updates(snapshot)
        FILES.fence(manager, store)
        FILES.do_import(manager, store, snapshot, FILES.signed(FILES.BOT, snapshot))
        target = copy_database(store.db)
        try:
            assert fingerprint(store.db) == fingerprint(target)
            assert not preserves(store.db, target)
        finally:
            target.close()
    finally:
        store.close()


def run():
    if os.geteuid() != 0:
        raise RuntimeError('legacy inbox rollback fixture requires a disposable root runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-legacy-rollback-') as name:
        root = Path(name)
        test_legacy_and_attempt_history(root)
        test_unverified_completion_blocks_rollback(root)
    print('legacy import records and uncertain attempts remain protected in rollback comparisons')


if __name__ == '__main__':
    run()
