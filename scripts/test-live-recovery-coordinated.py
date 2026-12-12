#!/usr/bin/env python3
"""Exercise coordinated capture with a real agent, lifecycle locks and MariaDB."""
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from threading import Event, Thread
import time
from unittest.mock import patch

import t4panel_coordinated_recovery as coordinated
import t4panel_database_credential_sql as dbsql
import t4panel_db_account_fence as dbfence
import t4panel_backup_read_lock as dbread
from t4panel_access_epoch import set_epoch
from t4panel_access_gate import set_denied
from t4panel_recovery_capture import verify_capture
from t4panel_source_fence import prepare
from t4panel_update_intake import set_paused


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LIVE = load('live_capture_fixture', 'test-live-recovery-systemd.py')
FIXTURE, TRACKED, PAIR = LIVE.FIXTURE, LIVE.TRACKED, LIVE.PAIR
BOT, PEER = LIVE.BOT, LIVE.PEER


def grant(bot, epoch):
    expiry = int(time.time()) + 600
    return TRACKED.worktrees.token(f'zone2:{bot}:{TRACKED.ZONE}:{epoch}:{expiry}:{expiry}', TRACKED.KEY)


def take(manager, root, binary_hash, paths, name, **overrides):
    tree, credentials, key, private = paths
    values = {'bot': BOT, 'source': PAIR.SOURCE, 'target': PAIR.TARGET, 'epoch': PAIR.EPOCH,
              'operation': PAIR.OPERATION, 'key_path': key, 'journal': root / 'journal',
              'owner': FIXTURE.WRITES.UID, 'worktree': tree, 'database': 'fence_test',
              'credentials': credentials, 'destination': private / name, 'unit': FIXTURE.UNIT,
              'expected_agent': binary_hash, 'fences': root / 'fences', 'gate_root': root / 'gate',
              'inbox_root': root / 'inbox', 'epoch_root': root / 'epochs'}
    values.update(overrides)
    return coordinated.capture_stopped(manager, **values)


def peer_write(base):
    token, operation = grant(PEER, 1), 'e' * 32
    code, body = TRACKED.call(base, 'POST', PEER, '', token,
        {'operationId': operation, 'sql': "UPDATE items SET value='peer' WHERE id=1", 'confirmWrite': True})
    TRACKED.worktrees.expect(code, 202, body)
    for _ in range(100):
        if TRACKED.read(base, PEER, operation, token)['status'] == 'completed':
            return
        time.sleep(0.1)
    raise AssertionError('peer did not complete its write')


def reject(callback, error_type, message):
    try:
        callback()
    except error_type as error:
        assert message in str(error), str(error)
        return
    raise AssertionError('unsafe coordinated capture was accepted')


def reject_preconditions(manager, root, binary_hash, paths):
    reject(lambda: take(manager, root, binary_hash, paths, 'wrong-operation', operation='a' * 32),
           ValueError, 'migration fence does not match')
    reject(lambda: take(manager, root, binary_hash, paths, 'wrong-source', source='other'),
           ValueError, 'source intent does not match')
    scheduler = manager.scheduler_lock_root / f't4panel-{BOT}-php.lock'
    with scheduler.open('rb') as held:
        fcntl.flock(held, fcntl.LOCK_SH | fcntl.LOCK_NB)
        reject(lambda: take(manager, root, binary_hash, paths, 'busy-cron'), TimeoutError, 'still draining')
    other_gate = root / 'other-gate'
    other_gate.mkdir(mode=0o755)
    set_denied(BOT, other_gate, True)
    reject(lambda: take(manager, root, binary_hash, paths, 'wrong-agent-gate', gate_root=other_gate),
           RuntimeError, 'agent is not configured for sealed journal capture')
    names = ('wrong-operation', 'wrong-source', 'busy-cron', 'wrong-agent-gate')
    assert not any((paths[3] / name).exists() for name in names)


def reject_shared_lock(path):
    with path.open('rb') as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return
    raise AssertionError('runtime lock was not held during capture')


def check_capture_result(result, paths, name, changed):
    assert len(result) == 1
    if changed:
        if changed == 'gate':
            assert isinstance(result[0], FileNotFoundError)
        elif changed == 'db-account':
            assert isinstance(result[0], RuntimeError) and 'database account fence' in str(result[0])
        elif changed == 'db-lock':
            assert isinstance(result[0], RuntimeError) and 'database read lock' in str(result[0])
        else:
            assert isinstance(result[0], ValueError) and str(result[0]) == 'held source lock was replaced'
        assert not (paths[3] / name).exists()
        return
    if isinstance(result[0], Exception):
        raise result[0]
    assert result[0]['captured'] and result[0]['localFencesHeldDuringCapture']
    assert not result[0]['sourceComplete'] and not result[0]['safeToActivate']
    snapshot, _ = verify_capture(paths[3] / name, BOT, PAIR.SOURCE, PAIR.TARGET,
                                  PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    assert [entry['operationId'] for entry in json.loads(snapshot)['records']] == ['d' * 32]


def run_capture(manager, root, base, binary_hash, paths, name, *, changed=None, account_fence=None):
    started, release, result = Event(), Event(), []
    original = LIVE.live.capture.backup.create
    original_lock, observed, writer = dbread.read_lock, [], None
    scheduler = manager.scheduler_lock_root / f't4panel-{BOT}-php.lock'
    previous = scheduler.with_suffix('.previous')
    def held(*args, **kwargs):
        started.set()
        if not release.wait(15):
            raise TimeoutError('capture fixture was not released')
        return original(*args, **kwargs)
    def task():
        try:
            result.append(take(manager, root, binary_hash, paths, name, account_fence=account_fence))
        except Exception as error:
            result.append(error)
    @contextmanager
    def observe_lock(*args, **kwargs):
        with original_lock(*args, **kwargs) as value:
            observed.append(value)
            yield value
    with patch.object(LIVE.live.capture.backup, 'create', side_effect=held), \
            patch.object(dbread, 'read_lock', side_effect=observe_lock):
        thread = Thread(target=task, daemon=True)
        thread.start()
        try:
            if not started.wait(15):
                if result and isinstance(result[0], Exception):
                    raise result[0]
                raise AssertionError('coordinated capture did not start')
            LIVE.denied(lambda: manager.start(BOT, timeout=0))
            LIVE.denied(lambda: set_paused(BOT, root / 'inbox', False))
            reject_shared_lock(manager.scheduler_lock_root / f't4panel-{BOT}-php.lock')
            reject_shared_lock(manager.runtime_root / BOT / 'execution.lock')
            code, body = TRACKED.call(base, 'GET', BOT, '', grant(BOT, 2))
            TRACKED.worktrees.expect(code, 401, body)
            if changed == 'gate':
                (root / 'gate' / (BOT + '.denied')).unlink()
            elif changed == 'scheduler':
                scheduler.rename(previous)
                scheduler.touch(mode=0o600)
            elif changed == 'db-account':
                user = account_fence['accounts'][0]['username']
                dbsql.command(account_fence['socket'], f"ALTER USER '{user}'@'localhost' ACCOUNT UNLOCK")
            elif changed == 'db-lock':
                assert observed and observed[0].process is not None
                observed[0].process.terminate()
                observed[0].process.wait(timeout=10)
            else:
                peer_write(base)
                if account_fence is not None:
                    assert all(dbfence.account_state(account_fence['socket'], row['username'])
                               for row in account_fence['accounts'])
                    writer = subprocess.Popen(dbread.client(account_fence['socket']) +
                        ['-e', "UPDATE fence_test.items SET value='after-capture' WHERE id=1"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    time.sleep(.3)
                    assert writer.poll() is None, 'external database writer escaped the table read lock'
        finally:
            release.set()
            thread.join(timeout=30)
            if changed == 'gate' and not (root / 'gate' / (BOT + '.denied')).exists():
                set_denied(BOT, root / 'gate', True)
            elif changed == 'scheduler' and previous.exists():
                scheduler.unlink(missing_ok=True)
                previous.rename(scheduler)
            elif changed == 'db-account':
                user = account_fence['accounts'][0]['username']
                dbsql.command(account_fence['socket'], f"ALTER USER '{user}'@'localhost' ACCOUNT LOCK")
            if writer is not None:
                try:
                    assert writer.wait(timeout=10) == 0
                finally:
                    if writer.poll() is None:
                        writer.kill(); writer.wait(timeout=10)
    assert not thread.is_alive()
    check_capture_result(result, paths, name, changed)
    if account_fence is not None and not changed:
        assert result[0]['dedicatedAccountsFenced']
        assert result[0]['databaseTablesReadLocked']


def account_fixture(root, socket):
    state = root / 'database-account-fence'
    state.mkdir(mode=0o700)
    accounts = [{'purpose': purpose, 'username': 't4' + BOT + suffix + 'a' * 12, 'password': password * 64}
                for purpose, suffix, password in (('panel', 'p', 'a'), ('runtime', 'r', 'b'))]
    for row in accounts:
        dbsql.create(socket, 'fence_test', row['username'], row['password'])
    return {'socket': socket, 'accounts': accounts, 'journalRoot': state}


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4-coordinated-recovery-') as name:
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
        manager, _routes, _runtime, _locks = TRACKED.fixture.lifecycle.fixture(root / 'life')
        database, socket, _client = TRACKED.fixture.start_database(root)
        try:
            paths = LIVE.inputs(root, socket)
            with FIXTURE.agent(root, binary, socket, access_roots=True) as (base, pid):
                token = grant(BOT, 1)
                code, body = TRACKED.submit(base, token, 'd' * 32, "UPDATE items SET value='saved' WHERE id=1")
                TRACKED.worktrees.expect(code, 202, body)
                assert TRACKED.await_status(base, 'd' * 32, token, 'completed')['affectedRows'] == 1
                manager.stop(BOT, timeout=0)
                reject(lambda: take(manager, root, digest, paths, 'unprepared'), FileNotFoundError, '')
                prepare(manager, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY,
                        root / 'gate', root / 'fences', root / 'inbox', root / 'epochs', 1)
                reject_preconditions(manager, root, digest, paths)
                run_capture(manager, root, base, digest, paths, 'good')
                run_capture(manager, root, base, digest, paths, 'changed-gate', changed='gate')
                run_capture(manager, root, base, digest, paths, 'changed-scheduler', changed='scheduler')
                account_fence = account_fixture(root, socket)
                run_capture(manager, root, base, digest, paths, 'database-accounts', account_fence=account_fence)
                run_capture(manager, root, base, digest, paths, 'account-unlocked', changed='db-account',
                            account_fence=account_fence)
                run_capture(manager, root, base, digest, paths, 'database-lock-lost', changed='db-lock',
                            account_fence=account_fence)
                run_capture(manager, root, base, digest, paths, 'database-accounts-retry', account_fence=account_fence)
                assert int(FIXTURE.command('show', FIXTURE.UNIT, '--property=MainPID', '--value').stdout) == pid
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('coordinated capture preserved local runtime fences and peer availability')


if __name__ == '__main__':
    main()
