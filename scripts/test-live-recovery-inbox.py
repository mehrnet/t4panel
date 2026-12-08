#!/usr/bin/env python3
"""Exercise atomic recovery and update-inbox capture on a disposable agent."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from threading import Event, Thread
from unittest.mock import patch

import t4panel_recovery_inbox as full
from t4panel_access_epoch import set_epoch
from t4panel_source_fence import prepare
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import set_paused
from t4panel_update_store import UpdateStore


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


COORD = load('inbox_coordinated_fixture', 'test-live-recovery-coordinated.py')
TRANSPORT = load('inbox_transport_fixture', 'test-recovery-inbox-tls.py')
LIVE, FIXTURE, TRACKED, PAIR = COORD.LIVE, COORD.FIXTURE, COORD.TRACKED, COORD.PAIR
BOT, PEER = COORD.BOT, COORD.PEER


def setup_inbox(root):
    for bot in (BOT, PEER):
        UpdateStore.provision(bot, root / 'inbox')
    store = UpdateStore(BOT, root / 'inbox')
    try:
        assert store.enqueue({'update_id': 5})
        lease, rows = store.claim(limit=1)
        assert rows[0][0] == 5 and store.mark_started(lease, 5) and store.ack(lease, [5]) == 1
        assert store.enqueue({'update_id': 10, 'message': {'text': 'synthetic'}})
        assert store.enqueue({'update_id': 11})
        lease, rows = store.claim(limit=1)
        assert rows[0][0] == 10 and store.mark_started(lease, 10) and store.mark_uncertain(lease, 10)
    finally:
        store.close()


def capture(manager, root, digest, paths, name):
    tree, credentials, key, private = paths
    return full.capture_with_inbox(manager, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION,
        key, root / 'journal', FIXTURE.WRITES.UID, tree, 'fence_test', credentials, private / name,
        unit=FIXTURE.UNIT, expected_agent=digest, fences=root / 'fences', gate_root=root / 'gate',
        inbox_root=root / 'inbox', epoch_root=root / 'epochs')


def verify(path):
    return full.verify_set(path, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)


def reject_busy_dispatch(manager, root, digest, paths):
    store = UpdateStore(BOT, root / 'inbox')
    try:
        lock = dispatch_lock(store)
        assert lock is not None
        try:
            COORD.reject(lambda: capture(manager, root, digest, paths, 'busy'), RuntimeError, 'dispatcher is busy')
            assert not (paths[3] / 'busy').exists()
        finally:
            os.close(lock)
    finally:
        store.close()


def check_set(paths):
    report = verify(paths[3] / 'set')
    assert report['verified'] and report['inboxTotal'] == 2 and not report['safeToActivate']
    recovery = paths[3] / 'set' / 'recovery'
    records = json.loads((recovery / 'journal.json').read_bytes())['records']
    assert [record['operationId'] for record in records] == ['d' * 32]
    database = paths[3] / 'set' / 'inbox' / f'updates-{BOT}.sqlite3'
    db = sqlite3.connect(database.as_uri() + '?mode=ro&immutable=1', uri=True)
    try:
        assert db.execute('SELECT update_id FROM receipts').fetchall() == [(5,)]
        assert db.execute('SELECT update_id FROM update_attempts').fetchall() == [(10,)]
        assert db.execute('SELECT update_id,state FROM updates ORDER BY update_id').fetchall() == [(10, 'leased'), (11, 'queued')]
    finally:
        db.close()


def exercise_capture(manager, root, base, digest, paths):
    started, release, result = Event(), Event(), []
    original = full._copy
    def held(*args, **kwargs):
        started.set()
        if not release.wait(15):
            raise TimeoutError('inbox capture was not released')
        return original(*args, **kwargs)
    def task():
        try:
            result.append(capture(manager, root, digest, paths, 'set'))
        except Exception as error:
            result.append(error)
    with patch.object(full, '_copy', side_effect=held):
        thread = Thread(target=task, daemon=True)
        thread.start()
        try:
            if not started.wait(20):
                if result and isinstance(result[0], Exception):
                    raise result[0]
                raise AssertionError('inbox snapshot did not start')
            LIVE.denied(lambda: manager.start(BOT, timeout=0))
            LIVE.denied(lambda: set_paused(BOT, root / 'inbox', False))
            COORD.reject_shared_lock(root / 'inbox' / f'dispatch-{BOT}.lock')
            COORD.peer_write(base)
        finally:
            release.set()
            thread.join(timeout=30)
    assert not thread.is_alive() and len(result) == 1
    if isinstance(result[0], Exception):
        raise result[0]
    assert result[0]['captured'] and result[0]['inboxIncluded'] and result[0]['localFencesHeldDuringCapture']
    assert not result[0]['telegramStateIncluded'] and not result[0]['sourceComplete'] and not result[0]['safeToActivate']
    check_set(paths)


def exercise_integrity(manager, root, digest, paths):
    dest = paths[3] / 'set'
    inbox_db = dest / 'inbox' / f'updates-{BOT}.sqlite3'
    original = inbox_db.read_bytes()
    inbox_db.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    try:
        LIVE.denied(lambda: verify(dest))
    finally:
        inbox_db.write_bytes(original)
    assert verify(dest)['inboxTotal'] == 2
    extra = dest / 'inbox' / 'unexpected'
    extra.write_bytes(b'')
    try:
        COORD.reject(lambda: verify(dest), ValueError, 'unexpected inbox snapshot content')
    finally:
        extra.unlink()
    LIVE.denied(lambda: full.verify_set(dest, BOT, PAIR.SOURCE, 'other', PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY))
    store = UpdateStore(BOT, root / 'inbox')
    try:
        assert store.enqueue({'update_id': 12})
    finally:
        store.close()
    capture(manager, root, digest, paths, 'other-set')
    assert verify(paths[3] / 'other-set')['inboxTotal'] == 3
    original_inbox = paths[3] / 'original-inbox'
    (dest / 'inbox').rename(original_inbox)
    try:
        shutil.copytree(paths[3] / 'other-set' / 'inbox', dest / 'inbox')
        COORD.reject(lambda: verify(dest), ValueError, 'set authentication failed')
    finally:
        shutil.rmtree(dest / 'inbox')
        original_inbox.rename(dest / 'inbox')
    assert verify(dest)['inboxTotal'] == 2
    with patch.object(full, '_copy', side_effect=OSError('injected snapshot interruption')):
        COORD.reject(lambda: capture(manager, root, digest, paths, 'interrupted'), OSError, 'injected')
    assert not (paths[3] / 'interrupted').exists()
    assert not any(path.name.startswith('.recovery-inbox-') for path in paths[3].iterdir())


def transfer_capture(paths):
    certs, target = paths[3] / 'transfer-certs', paths[3] / 'transfer-target'
    certs.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    server, client, pins = TRANSPORT.TLS.certificates(certs)
    received = TRANSPORT.stored(TRANSPORT.exchange(server, client, pins, target, paths[3] / 'set'))
    assert verify(received)['inboxTotal'] == 2


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4-recovery-inbox-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        FIXTURE.WRITES.journal(root / 'journal')
        FIXTURE.fences(root / 'fences')
        for directory in ('gate', 'epochs', 'inbox', 'life'):
            (root / directory).mkdir(mode=0o755)
        for bot in (BOT, PEER):
            set_epoch(bot, root / 'epochs', None, 1)
        setup_inbox(root)
        manager, _routes, _runtime, _locks = TRACKED.fixture.lifecycle.fixture(root / 'life')
        database, socket, _client = TRACKED.fixture.start_database(root)
        try:
            paths = LIVE.inputs(root, socket)
            with FIXTURE.agent(root, binary, socket, access_roots=True) as (base, pid):
                token = COORD.grant(BOT, 1)
                code, body = TRACKED.submit(base, token, 'd' * 32, "UPDATE items SET value='saved' WHERE id=1")
                TRACKED.worktrees.expect(code, 202, body)
                assert TRACKED.await_status(base, 'd' * 32, token, 'completed')['affectedRows'] == 1
                manager.stop(BOT, timeout=0)
                prepare(manager, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY,
                        root / 'gate', root / 'fences', root / 'inbox', root / 'epochs', 1)
                reject_busy_dispatch(manager, root, digest, paths)
                exercise_capture(manager, root, base, digest, paths)
                exercise_integrity(manager, root, digest, paths)
                transfer_capture(paths)
                assert int(FIXTURE.command('show', FIXTURE.UNIT, '--property=MainPID', '--value').stdout) == pid
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('recovery and queued-update set preserved locks, integrity and peer availability')


if __name__ == '__main__':
    main()
