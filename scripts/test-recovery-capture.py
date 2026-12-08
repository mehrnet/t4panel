#!/usr/bin/env python3
"""Exercise offline recovery capture and its journal lock on isolated fixtures."""
import importlib.util
import os
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch

import t4panel_recovery_capture as capture


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


PAIR = module('recovery_pair_fixture', 'test-recovery-pair.py')
WRITES = PAIR.WRITES


def setup(root):
    journal = WRITES.journal(root / 'journal')
    WRITES.populate(journal, WRITES.entry(PAIR.BOT, '1' * 32, 'completed', 7))
    WRITES.populate(journal, WRITES.entry(PAIR.PEER, '2' * 32, 'completed', 9))
    key, tree, credentials = root / 'key', root / 'worktree', root / 'database.cnf'
    key.write_bytes(PAIR.KEY)
    key.chmod(0o600)
    tree.mkdir(mode=0o700)
    credentials.write_text('fixture')
    credentials.chmod(0o600)
    return journal, key, tree, credentials


def run_capture(root, destination, values):
    journal, key, tree, credentials = values
    return capture.capture(PAIR.BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, key,
                           journal, WRITES.UID, tree, 'source_db', credentials, root / destination)


def test_capture(root):
    values = setup(root)
    journal = values[0]
    bundle = PAIR.BACKUP.fixture(root)
    def build(_bot, _tree, _database, _credentials, _key, destination):
        WRITES.denied(lambda: capture.Journal(journal, WRITES.UID).__enter__())
        shutil.copytree(bundle, destination)
    with patch.object(capture.backup, 'create', side_effect=build):
        result = run_capture(root, 'captured', values)
        assert result['captured'] and result['records'] == 1 and not result['sourceComplete']
        assert not result['safeToActivate']
        WRITES.denied(lambda: run_capture(root, 'captured', values))
    snapshot, _receipt = capture.verify_capture(root / 'captured', PAIR.BOT, PAIR.SOURCE, PAIR.TARGET,
                                                 PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    assert PAIR.PEER.encode() not in snapshot
    WRITES.denied(lambda: capture.verify_capture(root / 'captured', PAIR.PEER, PAIR.SOURCE, PAIR.TARGET,
                                                  PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY))
    journal_file = root / 'captured' / 'journal.json'
    journal_file.write_bytes(snapshot + b' ')
    WRITES.denied(lambda: capture.verify_capture(root / 'captured', PAIR.BOT, PAIR.SOURCE, PAIR.TARGET,
                                                  PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY))


def test_failures(root):
    values = setup(root)
    journal = values[0]
    bundle = PAIR.BACKUP.fixture(root)
    def change(_bot, _tree, _database, _credentials, _key, destination):
        shutil.copytree(bundle, destination)
        WRITES.populate(journal, WRITES.entry(PAIR.BOT, '1' * 32, 'completed', 8))
    with patch.object(capture.backup, 'create', side_effect=change):
        WRITES.denied(lambda: run_capture(root, 'changed', values))
    with patch.object(capture.backup, 'create', side_effect=OSError('synthetic dump failure')):
        WRITES.denied(lambda: run_capture(root, 'failed', values))
    assert not (root / 'changed').exists() and not (root / 'failed').exists()
    assert not any(path.name.startswith('.capture-recovery-') for path in root.iterdir())
    with capture.Journal(journal, WRITES.UID) as unlocked:
        assert unlocked.records(PAIR.PEER)[0]['affectedRows'] == 9


def run():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-recovery-capture-') as name:
        root = Path(name)
        for directory in ('success', 'failure'):
            (root / directory).mkdir(mode=0o700)
        test_capture(root / 'success')
        test_failures(root / 'failure')
    print('offline recovery capture passed journal locking, mutation, conflict and peer checks')


if __name__ == '__main__':
    run()
