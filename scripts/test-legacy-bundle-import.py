#!/usr/bin/env python3
"""Exercise received-bundle import, fencing, interruption and operator output."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch

import t4panel_legacy_bundle_command as command
import t4panel_legacy_bundle_import as importer
import t4panel_legacy_transfer_binding as binding
from t4panel_legacy_journal_evidence import _tag
from t4panel_legacy_transfer_files import names
from t4panel_legacy_transfer_manifest import verified
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import lock as intake_lock
from t4panel_update_store import UpdateStore


def module(filename):
    spec = importlib.util.spec_from_file_location('legacy_bundle_fixture', Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


FIXTURE = module('test-legacy-journal-evidence.py')
SOURCE, TARGET = FIXTURE.CAPTURE, FIXTURE.IMPORT
SOURCE_ZONE, TARGET_ZONE = 'pizza', 'pasta'


def rejects(callback, expected):
    try:
        callback()
    except expected:
        return
    raise AssertionError('unsafe bundle import was accepted')


def bundle_fixture(root):
    inbox, _receipt = SOURCE.fixture(root)
    evidence, _data, _signed = FIXTURE.evidence_fixture(root, inbox)
    bundle = root / 'bundle'
    bundle.mkdir(mode=0o700)
    shutil.copytree(inbox, bundle / inbox.name)
    shutil.copytree(evidence, bundle / evidence.name)
    result = verified(inbox, evidence, SOURCE.BOT, SOURCE.OPERATION, SOURCE.EPOCH, SOURCE.GENERATION, SOURCE.KEY)
    transfer = binding.build(SOURCE.BOT, SOURCE.OPERATION, SOURCE.EPOCH, SOURCE.GENERATION,
                             SOURCE_ZONE, TARGET_ZONE, SOURCE.KEY, result)
    FIXTURE.write(bundle / 'transfer.json', json.dumps(transfer).encode())
    return bundle


def check_invalid_inputs(manager, store, bundle):
    call = lambda **kwargs: importer.import_bundle(store, manager, SOURCE.OPERATION, SOURCE.EPOCH,
                                                   SOURCE.GENERATION, SOURCE.KEY, bundle,
                                                   source=SOURCE_ZONE, target=TARGET_ZONE, **kwargs)
    rejects(call, RuntimeError)
    TARGET.fence(manager, store)
    rejects(lambda: call(offset=-1), ValueError)
    rejects(lambda: call(limit=101), ValueError)
    rejects(lambda: importer.import_bundle(store, manager, SOURCE.OPERATION, SOURCE.EPOCH,
                                          'd' * 32, SOURCE.KEY, bundle, source=SOURCE_ZONE, target=TARGET_ZONE), ValueError)
    rejects(lambda: importer.import_bundle(store, manager, SOURCE.OPERATION, SOURCE.EPOCH,
                                          SOURCE.GENERATION, b'x' * 32, bundle, source=SOURCE_ZONE, target=TARGET_ZONE), ValueError)
    rejects(lambda: importer.import_bundle(store, manager, SOURCE.OPERATION, SOURCE.EPOCH,
                                          SOURCE.GENERATION, SOURCE.KEY, bundle, source=SOURCE_ZONE, target='sushi'), ValueError)
    evidence = bundle / names(SOURCE.BOT, SOURCE.OPERATION)[1] / 'evidence.json'
    original = evidence.read_bytes()
    changed = json.loads(original)
    changed['records'][0]['payloadSha256'] = '0' * 64
    changed['evidenceTag'] = _tag(changed, SOURCE.KEY)
    FIXTURE.write(evidence, json.dumps(changed).encode())
    rejects(call, ValueError)
    FIXTURE.write(evidence, original)
    with intake_lock(store.bot, store.root, exclusive=True, owner=0):
        rejects(call, BlockingIOError)
    dispatch = dispatch_lock(store)
    try:
        rejects(call, RuntimeError)
    finally:
        os.close(dispatch)
    assert store.stats()['total'] == 0


def check_retry_and_command(root, manager, store, bundle):
    call = lambda: importer.import_bundle(store, manager, SOURCE.OPERATION, SOURCE.EPOCH,
                                         SOURCE.GENERATION, SOURCE.KEY, bundle, source=SOURCE_ZONE, target=TARGET_ZONE)
    with patch.object(importer, 'compare', side_effect=OSError('synthetic review interruption')):
        rejects(call, importer.ReviewIncomplete)
    assert [row['updateId'] for row in store.uncertain()] == [42]
    result = call()
    assert result['import']['alreadyApplied'] and result['review']['total'] == 2
    assert result['review']['items'][0]['targetState'] == 'uncertain'
    assert result['review']['executionDrained'] == 'unknown' and not result['safeToActivate']
    rejects(lambda: manager.start(store.bot, timeout=0), RuntimeError)
    key_path = root / 'capture.key'
    FIXTURE.write(key_path, SOURCE.KEY)
    args = ['--bot-id', SOURCE.BOT, '--operation', SOURCE.OPERATION, '--epoch', str(SOURCE.EPOCH),
            '--source-generation', SOURCE.GENERATION, '--source', SOURCE_ZONE, '--target', TARGET_ZONE,
            '--key-file', str(key_path), '--bundle-dir', str(bundle),
            '--inbox-root', str(store.root), '--offset', '1', '--limit', '1']
    output = io.StringIO()
    with patch.object(command, '_manager', return_value=manager), contextlib.redirect_stdout(output):
        assert command.main(args) == 0
    assert json.loads(output.getvalue())['review']['items'][0]['sourceState'] == 'legacy_unknown'
    errors = io.StringIO()
    with patch.object(command, '_manager', return_value=manager), contextlib.redirect_stderr(errors):
        assert command.main(args + ['--limit', '101']) == 1
    assert json.loads(errors.getvalue())['importMayHaveCommitted'] is True


def run():
    if os.geteuid() != 0:
        raise RuntimeError('legacy bundle import fixture requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-bundle-import-') as name:
        root = Path(name)
        bundle = bundle_fixture(root)
        manager, store, _snapshot = TARGET.setup(root / 'target')
        peer = None
        try:
            check_invalid_inputs(manager, store, bundle)
            UpdateStore.provision(TARGET.PEER, store.root, owner=0)
            peer = UpdateStore(TARGET.PEER, store.root, owner=0)
            assert peer.enqueue({'update_id': 123})
            check_retry_and_command(root, manager, store, bundle)
            assert peer.stats()['total'] == 1
        finally:
            store.close()
            if peer is not None:
                peer.close()
    print('legacy bundle import passed fencing, invalid evidence, interrupted review, retry and peer checks')


if __name__ == '__main__':
    run()
