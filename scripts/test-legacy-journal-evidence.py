#!/usr/bin/env python3
"""Exercise read-only journal reconciliation against disposable target state."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from t4panel_legacy_inbox_capture import sign_captured
from t4panel_legacy_inbox_import import import_fenced
from t4panel_legacy_journal_compare import compare
from t4panel_legacy_journal_evidence import _tag, verify
from t4panel_legacy_journal_inspect import inspect, read_capture_key
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import lock as intake_lock


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


IMPORT = module('legacy_import_fixture', 'test-legacy-inbox-import.py')
CAPTURE = module('legacy_capture_contract', 'test-legacy-inbox-capture-contract.py')
IMPORT.OPERATION = CAPTURE.OPERATION


def write(path, body):
    path.write_bytes(body)
    path.chmod(0o600)


def evidence_fixture(root, wrapper):
    signed = sign_captured(CAPTURE.BOT, CAPTURE.OPERATION, CAPTURE.EPOCH, CAPTURE.GENERATION, CAPTURE.KEY, wrapper)
    pending = (wrapper / 'snapshot' / 'pending' / '42.json').read_bytes()
    data = {'schema': 1, 'botId': CAPTURE.BOT, 'operationId': CAPTURE.OPERATION, 'epoch': CAPTURE.EPOCH,
            'generation': CAPTURE.GENERATION, 'seal': 'a' * 32, 'journalDigest': '1' * 64,
            'spoolDigest': '2' * 64, 'inboxDigest': signed['digest'], 'inboxProofTag': '3' * 64,
            'journalCaptureTag': '4' * 64, 'sourceComplete': False, 'executionDrained': 'unknown',
            'safeToActivate': False, 'records': [{'sequence': 1, 'key': '42', 'status': 'accepted',
                                                 'payloadSha256': hashlib.sha256(pending.strip()).hexdigest()}]}
    data['evidenceTag'] = _tag(data, CAPTURE.KEY)
    evidence = root / f'legacy-journal-evidence-{CAPTURE.BOT}-{CAPTURE.OPERATION}'
    evidence.mkdir(mode=0o700)
    write(evidence / 'evidence.json', json.dumps(data).encode())
    return evidence, data, signed


def checked(store, manager, evidence, wrapper, **kwargs):
    return compare(store, manager, CAPTURE.OPERATION, CAPTURE.EPOCH, CAPTURE.GENERATION, CAPTURE.KEY,
                   evidence, wrapper, **kwargs)


def test_comparison(root):
    wrapper, _ = CAPTURE.fixture(root)
    evidence, data, signed = evidence_fixture(root, wrapper)
    manager, store, _unused = IMPORT.setup(root / 'target')
    peer_manager = peer_store = None
    try:
        IMPORT.fence(manager, store)
        IMPORT.rejects(lambda: checked(store, manager, evidence, wrapper), ValueError)
        result = import_fenced(store, manager, CAPTURE.OPERATION, CAPTURE.EPOCH, CAPTURE.KEY,
                               signed['tag'], wrapper / 'snapshot')
        assert result['pending'] == 1 and result['unverifiedDone'] == 1
        before, changes = store.stats(), store.db.total_changes
        report = checked(store, manager, evidence, wrapper, limit=1)
        assert report['total'] == 2 and report['notInJournalPending'] == 0 and report['notInJournalDone'] == 1
        assert report['items'] == [{'sequence': 1, 'key': '42', 'sourceState': 'accepted', 'targetState': 'uncertain'}]
        assert report['sourceScope'] == 'journal_only' and report['sourceComplete'] is False
        assert report['executionDrained'] == 'unknown' and not report['safeToActivate']
        assert checked(store, manager, evidence, wrapper, offset=1)['items'] == [
            {'sequence': None, 'key': '41', 'sourceState': 'legacy_unknown', 'targetState': 'unverified_receipt'}]
        assert store.stats() == before and store.db.total_changes == changes
        key_path = root / 'capture.key'
        write(key_path, CAPTURE.KEY)
        result = inspect(store.bot, CAPTURE.OPERATION, CAPTURE.EPOCH, CAPTURE.GENERATION, key_path,
                         evidence, wrapper, manager, root=store.root, limit=1)
        assert result == report and read_capture_key(key_path) == CAPTURE.KEY
        key_path.chmod(0o644)
        IMPORT.rejects(lambda: read_capture_key(key_path), ValueError)
        key_path.chmod(0o600)
        symlink = root / 'linked.key'
        symlink.symlink_to(key_path)
        IMPORT.rejects(lambda: read_capture_key(symlink), OSError)
        with patch('t4panel_legacy_journal_compare._report', side_effect=RuntimeError('synthetic interruption')):
            IMPORT.rejects(lambda: checked(store, manager, evidence, wrapper), RuntimeError)
        assert not store.db.in_transaction and store.stats() == before
        with intake_lock(store.bot, store.root, exclusive=True, owner=0):
            IMPORT.rejects(lambda: checked(store, manager, evidence, wrapper), BlockingIOError)
        busy_dispatch = dispatch_lock(store)
        assert busy_dispatch is not None
        try:
            IMPORT.rejects(lambda: checked(store, manager, evidence, wrapper), RuntimeError)
        finally:
            os.close(busy_dispatch)
        assert checked(store, manager, evidence, wrapper, limit=1) == report
        assert manager.state(store.bot)['state'] == 'stopped'
        for kwargs in ({'offset': -1}, {'offset': True}, {'limit': 0}, {'limit': 101}):
            IMPORT.rejects(lambda: checked(store, manager, evidence, wrapper, **kwargs), ValueError)
        broken = copy.deepcopy(data)
        broken['records'][0]['status'] = 'completed'
        write(evidence / 'evidence.json', json.dumps(broken).encode())
        IMPORT.rejects(lambda: checked(store, manager, evidence, wrapper), ValueError)
        broken['evidenceTag'] = _tag(broken, CAPTURE.KEY)
        broken['records'][0]['payloadSha256'] = 'f' * 64
        broken['evidenceTag'] = _tag(broken, CAPTURE.KEY)
        write(evidence / 'evidence.json', json.dumps(broken).encode())
        IMPORT.rejects(lambda: checked(store, manager, evidence, wrapper), ValueError)
        write(evidence / 'evidence.json', json.dumps(data).encode())
        broken = copy.deepcopy(data)
        broken['records'].append({'sequence': 2, 'key': '50', 'status': 'completed', 'payloadSha256': 'e' * 64})
        broken['evidenceTag'] = _tag(broken, CAPTURE.KEY)
        write(evidence / 'evidence.json', json.dumps(broken).encode())
        IMPORT.rejects(lambda: checked(store, manager, evidence, wrapper, limit=1), ValueError)
        assert not store.db.in_transaction and store.stats() == before
        write(evidence / 'evidence.json', json.dumps(data).encode())
        IMPORT.rejects(lambda: verify(evidence, CAPTURE.BOT, CAPTURE.OPERATION, CAPTURE.EPOCH,
                                      CAPTURE.GENERATION, b'x' * 32), ValueError)
        peer_manager, peer_store, _ = IMPORT.setup(root / 'peer', IMPORT.PEER)
        IMPORT.fence(peer_manager, peer_store)
        IMPORT.rejects(lambda: checked(peer_store, peer_manager, evidence, wrapper), ValueError)
        assert peer_store.stats()['total'] == 0 and store.stats() == before and store.db.total_changes == changes
    finally:
        store.close()
        if peer_store is not None:
            peer_store.close()


def run():
    if os.geteuid() != 0:
        raise RuntimeError('journal reconciliation requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-journal-reconcile-') as name:
        test_comparison(Path(name))
    print('authenticated journal evidence compared without retries or target mutations')


if __name__ == '__main__':
    run()
