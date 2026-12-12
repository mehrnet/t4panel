#!/usr/bin/env python3
"""Rehearse a stopped-bot backup against a real agent and disposable MariaDB."""
import fcntl
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
from unittest.mock import patch

import t4panel_stopped_backup as backup
import t4panel_stopped_backup_set as backup_set
from t4panel_backup_agent_guard import AgentGuard
from t4panel_update_intake import set_paused
import test_stopped_backup_fixture as fixture
import test_stopped_backup_interruption as interruption
import test_stopped_backup_capacity as capacity_checks

BOT, PEER, KEY = fixture.BOT, fixture.PEER, fixture.KEY
FIXTURE, TRACKED = fixture.FIXTURE, fixture.TRACKED


def rejected(action):
    try:
        action()
    except (ValueError, RuntimeError, OSError, TimeoutError):
        return
    raise AssertionError('unsafe stopped backup was accepted')


def take(manager, root, key, guard, binding, operation):
    destination = root / 'private' / (BOT + '-' + operation)
    return backup.capture(manager, BOT, root / 'worktrees', lambda: binding,
                          key, destination, operation, guard=guard,
                          fences=root / 'fences', inbox_root=root / 'inbox')


def take_running(manager, root, key, guard, binding, operation):
    destination = root / 'private' / (BOT + '-' + operation)
    return backup.capture_running(manager, BOT, root / 'worktrees', lambda: binding,
                                  key, destination, operation, guard=guard,
                                  fences=root / 'fences', inbox_root=root / 'inbox',
                                  recovery_root=root / 'backup-journal', timeout=1)


def peer_available(base):
    token = TRACKED.grant(PEER)
    request = {'table': 'items', 'column': 'value', 'key': '1', 'expected': 'peer', 'value': 'updated'}
    code, body = TRACKED.worktrees.call(base, 'PUT', f'/v1/database/{PEER}', token, request)
    TRACKED.worktrees.expect(code, 200, body)


def hold_and_capture(manager, root, key, guard, binding, base, client, operation, change=None):
    started, release, result = Event(), Event(), []
    original = backup.backup.create
    def held(*args, **kwargs):
        started.set()
        if not release.wait(20):
            raise TimeoutError('backup fixture was not released')
        return original(*args, **kwargs)
    def task():
        try:
            result.append(take(manager, root, key, guard, binding, operation))
        except Exception as error:
            result.append(error)
    tree = root / 'worktrees' / BOT
    moved = root / 'worktrees' / (BOT + '.original')
    writer = None
    with patch.object(backup.backup, 'create', side_effect=held):
        thread = Thread(target=task, daemon=True)
        thread.start()
        try:
            if not started.wait(25):
                if result and isinstance(result[0], Exception):
                    raise result[0]
                raise AssertionError('backup did not acquire its fences')
            rejected(lambda: manager.start(BOT, timeout=0))
            rejected(lambda: set_paused(BOT, root / 'inbox', True))
            for path in (manager.scheduler_lock_root / f't4panel-{BOT}-php.lock',
                         manager.runtime_root / BOT / 'execution.lock'):
                with path.open('rb') as probe:
                    rejected(lambda: fcntl.flock(probe, fcntl.LOCK_SH | fcntl.LOCK_NB))
            request = {'table': 'items', 'column': 'value', 'key': '1', 'expected': 'initial', 'value': 'blocked'}
            code, body = TRACKED.worktrees.call(base, 'PUT', f'/v1/database/{BOT}', TRACKED.grant(BOT), request)
            TRACKED.worktrees.expect(code, 503, body)
            if change == 'binding':
                binding['database'] = 'peer_test'
            elif change == 'tree':
                tree.rename(moved)
                tree.mkdir(mode=0o700)
            else:
                peer_available(base)
                writer = subprocess.Popen(client + ['-e', "UPDATE fence_test.items SET value='after' WHERE id=1"],
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                time.sleep(.3)
                assert writer.poll() is None, 'selected database was not read-locked'
        finally:
            release.set()
            thread.join(timeout=90)
            if change == 'binding':
                binding['database'] = 'fence_test'
            elif change == 'tree' and moved.exists():
                tree.rmdir()
                moved.rename(tree)
            if writer is not None:
                if writer.poll() is None:
                    writer.wait(timeout=15)
                assert writer.returncode == 0
    assert not thread.is_alive() and len(result) == 1
    destination = root / 'private' / (BOT + '-' + operation)
    if change:
        assert isinstance(result[0], Exception) and not destination.exists()
        return None
    if isinstance(result[0], Exception):
        raise result[0]
    assert result[0]['verified'] and not result[0]['safeToActivate']
    assert not result[0]['externalWritersFenced'] and not result[0]['telegramStateIncluded']
    assert result[0]['databaseDefaultsCaptured'] and result[0]['baseTableCount'] == 1
    assert result[0]['databaseObjects']['counts']['baseTables'] == 1
    assert result[0]['databaseRows']['tables'] == 1 and result[0]['databaseRows']['rows'] == 1
    assert result[0]['databaseDefaults'] == {'characterSet': 'utf8mb4', 'collation': 'utf8mb4_unicode_ci'}
    return destination


def tampering(root, destination, operation):
    rejected(lambda: backup_set.verify(destination, BOT, operation, b'x' * 32))
    rejected(lambda: backup_set.verify(destination, PEER, operation, KEY))
    rejected(lambda: backup_set.verify(destination, BOT, 'f' * 32, KEY))
    for path in (destination / 'set.json', destination / 'backup' / 'backup.tar.gz',
                 destination / 'inbox' / f'updates-{BOT}.sqlite3'):
        original = path.read_bytes()
        path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        try:
            rejected(lambda: backup_set.verify(destination, BOT, operation, KEY))
        finally:
            path.write_bytes(original)
    extra = destination / 'inbox' / 'unexpected'
    extra.write_bytes(b'')
    try:
        rejected(lambda: backup_set.verify(destination, BOT, operation, KEY))
    finally:
        extra.unlink()
    assert backup_set.verify(destination, BOT, operation, KEY)['verified']
    receipt = destination / 'set.json'
    current = receipt.read_bytes()
    metadata = json.loads(current)
    legacy = backup_set.make(destination, BOT, operation, KEY, metadata['createdAt'])
    receipt.write_bytes(legacy)
    try:
        assert not backup_set.verify(destination, BOT, operation, KEY)['databaseDefaultsCaptured']
    finally:
        receipt.write_bytes(current)


def command_path(manager, root, digest, key):
    cli = fixture.load('stopped_backup_cli', 'stopped-test-bot-backup.py')
    stdout, stderr = StringIO(), StringIO()
    args = ['stopped-test-bot-backup', BOT, '--agent-sha256', digest, '--key-file', str(key),
            '--destination-root', str(root / 'private'), '--recovery-root', str(root / 'backup-journal'),
            '--drain-timeout', '1']
    with patch.object(cli, 'FENCES', root / 'fences'), patch.object(cli, 'INBOX', root / 'inbox'), \
            patch.object(cli, 'WORKTREES', root / 'worktrees'), patch.object(cli, 'AGENT_USER', 'nobody'), \
            patch.object(cli, 'REGISTRY', root / 'registry' / 'databases.json'), \
            patch.object(cli, 'manager', return_value=manager), patch.object(sys, 'argv', args), \
            redirect_stdout(stdout), redirect_stderr(stderr):
        assert cli.main() == 0, stderr.getvalue()
    result = json.loads(stdout.getvalue())
    destination = root / 'private' / (BOT + '-' + result['operationId'])
    assert result['verified'] and backup_set.verify(destination, BOT, result['operationId'], KEY)['verified']
    assert manager.state(BOT)['state'] == 'running' and not stderr.getvalue()


def isolated_restore(root, destination, key, operation):
    scratch = root / 'scratch'
    scratch.mkdir(mode=0o700)
    cli = fixture.load('verify_stopped_backup_cli', 'verify-test-bot-backup.py')
    result = cli.verify(BOT, operation, destination, key, scratch)
    assert result['verified'] and result['gitIntegrityVerified'] and result['baseTableCount'] == 1
    assert result['databaseObjectsVerified'] and result['databaseRowsVerified']
    assert result['databaseDefaults']['collation'] == 'utf8mb4_unicode_ci'
    assert (result['inboxTotal'], result['inboxQueued'], result['inboxLeased']) == (2, 1, 1)
    assert not result['telegramStateIncluded'] and not result['safeToActivate']
    assert [entry.name for entry in scratch.iterdir()] == ['.backup-capacity.lock']
    rejected(lambda: cli.verify(BOT, operation, destination, key, destination))


def exercise(root, binary, digest, key, head, manager, readiness, socket, client, target_socket):
    binding = fixture.binding(socket)
    FIXTURE.WRITES.journal(root / 'journal')
    with FIXTURE.agent(root, binary, socket):
        rejected(lambda: AgentGuard(FIXTURE.UNIT, digest, root / 'fences', FIXTURE.WRITES.UID))
    with fixture.agent_without_journal(root, binary, socket) as (base, pid):
        rejected(lambda: fixture.guard(root, '0' * 64))
        rejected(lambda: AgentGuard(FIXTURE.UNIT, digest, root / 'fences', FIXTURE.WRITES.UID,
                                    registry=root / 'fences' / 'different.json'))
        guard = fixture.guard(root, digest)
        manager.start(BOT, timeout=0)
        rejected(lambda: take(manager, root, key, guard, binding, '0' * 32))
        with patch.object(backup, '_copy', side_effect=RuntimeError('injected snapshot failure')):
            rejected(lambda: take_running(manager, root, key, guard, binding, '4' * 32))
        assert manager.state(BOT)['state'] == 'running' and readiness.enabled(BOT)
        assert not (root / 'private' / (BOT + '-' + '4' * 32)).exists()
        assert not list((root / 'backup-journal').iterdir())
        manager.stop(BOT, timeout=0)
        hold_and_capture(manager, root, key, guard, binding, base, client, '1' * 32, change='binding')
        hold_and_capture(manager, root, key, guard, binding, base, client, '2' * 32, change='tree')
        operation = '3' * 32
        destination = hold_and_capture(manager, root, key, guard, binding, base, client, operation)
        assert readiness.enabled(PEER) and manager.state(BOT)['state'] == 'stopped'
        manager.start(BOT, timeout=0)
        assert manager.state(BOT)['state'] == 'running'
        tampering(root, destination, operation)
        fixture.restore(root, destination, key, target_socket, head, operation)
        isolated_restore(root, destination, key, operation)
        assert take_running(manager, root, key, guard, binding, '5' * 32)['verified']
        assert manager.state(BOT)['state'] == 'running' and readiness.enabled(PEER)
        command_path(manager, root, digest, key)
        interruption.exercise(manager, root, key, guard, binding)
        capacity_checks.exercise(manager, root, key, guard, binding)
        assert int(FIXTURE.command('show', FIXTURE.UNIT, '--property=MainPID', '--value').stdout) == pid


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4-stopped-backup-') as name:
        root = Path(name)
        binary, digest, key, head, manager, readiness = fixture.prepare(root, Path(sys.argv[1]).resolve())
        source, socket, client = TRACKED.fixture.start_database(root)
        try:
            fixture.command(client + ['-e', 'ALTER DATABASE fence_test CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci'])
            target, target_socket = fixture.DB.start_server(root, 'target')
            try:
                exercise(root, binary, digest, key, head, manager, readiness, socket, client, target_socket)
            finally:
                fixture.DB.stop_server(target)
        finally:
            source.terminate()
            source.wait(timeout=15)
    print('stopped backup fenced one bot, preserved its peer and restored synthetic Git, SQL and inbox')


if __name__ == '__main__':
    main()
