#!/usr/bin/env python3
"""Exercise journal-aware cold backups on an isolated agent and MariaDB."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
from threading import Event, Thread
from unittest.mock import patch

from t4panel_backup_agent_guard import AgentGuard
from t4panel_backup_journal_guard import JournalGuard
import t4panel_live_journal_format as wire
import t4panel_sealed_backup as sealed
import t4panel_stopped_backup as backup
import t4panel_stopped_backup_set as backup_set
import test_stopped_backup_fixture as fixture
import test_stopped_backup_sessions as session_checks
import test_stopped_session_merge as merge_checks

LIVE, FIXTURE, TRACKED = fixture.LIVE, fixture.FIXTURE, fixture.TRACKED
BOT, PEER, KEY = fixture.BOT, fixture.PEER, fixture.KEY
PAIR = LIVE.PAIR
SESSION = fixture.load('journal_session_provision', 'provision-session-revocation.py')
SEALED = fixture.load('journal_sealed_fixture', 'test-sealed-test-backup.py')


def registry(root, socket):
    directory = root / 'registry'
    directory.mkdir(mode=0o750)
    group = pwd.getpwnam('nobody').pw_gid
    os.chown(directory, 0, group)
    path = directory / 'databases.json'
    peer = {'botId': PEER, 'socket': str(socket), 'database': 'peer_test',
            'username': 'peer', 'password': 'fixture', 'writable': True}
    path.write_text(json.dumps({'schema': 1, 'bindings': [fixture.binding(socket), peer]}))
    os.chown(path, 0, group)
    path.chmod(0o640)
    return path


def take(manager, root, key, guard, binding, operation):
    return backup.capture_running(manager, BOT, root / 'worktrees', lambda: binding, key,
        root / 'private' / (BOT + '-' + operation), operation, guard=guard, fences=root / 'fences',
        inbox_root=root / 'inbox', recovery_root=root / 'backup-journal', timeout=1)


def capture_with_peer(manager, root, key, guard, binding, base):
    started, release, result = Event(), Event(), []
    original = backup.backup.create
    def held(*args, **kwargs):
        started.set()
        if not release.wait(25):
            raise TimeoutError('backup fixture was not released')
        return original(*args, **kwargs)
    def run():
        try:
            result.append(take(manager, root, key, guard, binding, '1' * 32))
        except Exception as error:
            result.append(error)
    with patch.object(backup.backup, 'create', side_effect=held):
        thread = Thread(target=run, daemon=True)
        thread.start()
        try:
            if not started.wait(25):
                if result and isinstance(result[0], Exception):
                    raise result[0]
                raise AssertionError('journal-aware backup did not start')
            code, body = TRACKED.submit(base, TRACKED.grant(BOT), 'd' * 32,
                                        "UPDATE items SET value='blocked' WHERE id=1")
            TRACKED.worktrees.expect(code, 503, body)
            session_checks.blocked(base, BOT, TRACKED)
            LIVE.peer_write(base)
        finally:
            release.set()
            thread.join(timeout=90)
    assert not thread.is_alive() and len(result) == 1
    if isinstance(result[0], Exception):
        raise result[0]
    assert result[0]['verified'] and result[0]['writeJournalIncluded'] and not result[0]['safeToActivate']
    assert manager.state(BOT)['state'] == 'running'
    return root / 'private' / (BOT + '-' + '1' * 32)


def inspect_backup(root, destination):
    operation = '1' * 32
    report = backup_set.verify(destination, BOT, operation, KEY)
    assert report['writeJournalIncluded'] and report['databaseDefaultsCaptured']
    assert report['databaseObjects']['counts']['baseTables'] == report['baseTableCount']
    assert report['databaseRows']['tables'] == report['baseTableCount']
    data = (destination / 'journal.json').read_bytes()
    observed = wire.verify(data, BOT, PAIR.SOURCE, operation, backup_set.journal_key(KEY))
    assert [(row['operationId'], row['status']) for row in observed['records']] == [
        ('a' * 32, 'completed'), ('b' * 32, 'unconfirmed')]
    session_checks.verify(destination, BOT, operation, KEY, PAIR.SOURCE, LIVE.denied)
    assert PEER.encode() not in data and b'UPDATE ' not in data
    LIVE.denied(lambda: backup_set.verify(destination, BOT, operation, b'x' * 32))
    path = destination / 'journal.json'
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    try:
        LIVE.denied(lambda: backup_set.verify(destination, BOT, operation, KEY))
    finally:
        path.write_bytes(data)
    assert backup_set.verify(destination, BOT, operation, KEY)['writeJournalIncluded']


def encryption(root, destination, key):
    operation = '1' * 32
    archive_dir, recovered_dir = root / 'encrypted', root / 'recovered'
    archive_dir.mkdir(mode=0o700)
    recovered_dir.mkdir(mode=0o700)
    identity, recipient = SEALED.keys(root / 'private', 'age-key')
    archive = archive_dir / (BOT + '-' + operation + '.age')
    restored = recovered_dir / (BOT + '-' + operation)
    assert sealed.seal(destination, archive, BOT, operation, key, recipient)['verified']
    assert sealed.unseal(archive, restored, BOT, operation, key, identity)['verified']
    report = backup_set.verify(restored, BOT, operation, KEY)
    assert report['writeJournalIncluded'] and report['sessionStateIncluded']
    assert report['databaseObjects'] == backup_set.verify(destination, BOT, operation, KEY)['databaseObjects']
    assert report['databaseRows'] == backup_set.verify(destination, BOT, operation, KEY)['databaseRows']
    assert (restored / 'journal.json').read_bytes() == (destination / 'journal.json').read_bytes()


def changed_history(manager, root, key, guard, binding):
    path = root / 'journal' / f"{BOT}.{'b' * 32}.json"
    original, copy = path.read_bytes(), backup._copy
    def change(*args, **kwargs):
        copy(*args, **kwargs)
        record = json.loads(original)
        record['digest'] = 'f' * 64
        path.write_bytes(wire.encoded(record))
    try:
        with patch.object(backup, '_copy', side_effect=change):
            LIVE.denied(lambda: take(manager, root, key, guard, binding, '2' * 32))
    finally:
        path.write_bytes(original)
    assert manager.state(BOT)['state'] == 'running'
    assert not (root / 'private' / (BOT + '-' + '2' * 32)).exists()


def changed_agent(manager, root, key, guard, binding):
    original = backup._copy
    def restart(*args, **kwargs):
        original(*args, **kwargs)
        FIXTURE.command('restart', FIXTURE.UNIT)
    with patch.object(backup, '_copy', side_effect=restart):
        LIVE.denied(lambda: take(manager, root, key, guard, binding, '3' * 32))
    assert manager.state(BOT)['state'] == 'running'
    assert not (root / 'private' / (BOT + '-' + '3' * 32)).exists()


def unheld_fence(root, guard):
    directory = os.open(root / 'fences', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    fence = os.open(root / 'fences' / (BOT + '.lock'), os.O_RDONLY | os.O_CLOEXEC)
    try:
        def observe():
            with guard.observe(BOT, directory, fence):
                pass
        LIVE.denied(observe)
    finally:
        os.close(fence)
        os.close(directory)


def command_path(manager, root, digest, key):
    cli = fixture.load('journal_stopped_backup_cli', 'stopped-test-bot-backup.py')
    stdout, stderr = StringIO(), StringIO()
    args = ['stopped-test-bot-backup', BOT, '--agent-sha256', digest, '--key-file', str(key),
            '--destination-root', str(root / 'private'), '--recovery-root', str(root / 'backup-journal'),
            '--drain-timeout', '1', '--journal', str(root / 'journal'), '--zone', PAIR.SOURCE,
            '--session-root', str(root / 'sessions'), '--session-seals', str(root / 'seals')]
    with patch.object(cli, 'FENCES', root / 'fences'), patch.object(cli, 'INBOX', root / 'inbox'), \
            patch.object(cli, 'WORKTREES', root / 'worktrees'), patch.object(cli, 'AGENT_USER', 'nobody'), \
            patch.object(cli, 'REGISTRY', root / 'registry' / 'databases.json'), \
            patch.object(cli, 'manager', return_value=manager), patch.object(sys, 'argv', args), \
            redirect_stdout(stdout), redirect_stderr(stderr):
        assert cli.main() == 0, stderr.getvalue()
    result = json.loads(stdout.getvalue())
    assert result['writeJournalIncluded'] and result['sessionStateIncluded']
    assert manager.state(BOT)['state'] == 'running'


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    TRACKED.ZONE = PAIR.SOURCE
    with tempfile.TemporaryDirectory(prefix='t4-stopped-journal-') as name:
        root = Path(name)
        binary, digest, key, head, manager, readiness = fixture.prepare(root, Path(sys.argv[1]).resolve())
        FIXTURE.WRITES.journal(root / 'journal')
        FIXTURE.WRITES.populate(root / 'journal', FIXTURE.WRITES.entry(BOT, 'b' * 32, 'unconfirmed', None))
        sessions, seals = root / 'sessions', root / 'seals'
        sessions.mkdir(mode=0o700)
        seals.mkdir(mode=0o700)
        account = pwd.getpwnam('nobody')
        os.chown(sessions, account.pw_uid, account.pw_gid)
        for bot in (BOT, PEER):
            SESSION.provision(sessions, bot, account.pw_uid, account.pw_gid, seals=seals)
        database, socket, client = TRACKED.fixture.start_database(root)
        try:
            fixture.command(client + ['-e', 'ALTER DATABASE fence_test CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci'])
            registered = registry(root, socket)
            with FIXTURE.agent(root, binary, socket, session_root=sessions, database_registry=registered,
                               worktrees=root / 'worktrees') as (base, pid):
                LIVE.denied(lambda: AgentGuard(FIXTURE.UNIT, digest, root / 'fences', FIXTURE.WRITES.UID))
                guard = JournalGuard(FIXTURE.UNIT, digest, root / 'journal', root / 'fences', FIXTURE.WRITES.UID,
                    bot=BOT, zone=PAIR.SOURCE, session_root=sessions, registry=registered,
                    worktrees=root / 'worktrees', socket=socket, session_seals=seals)
                unheld_fence(root, guard)
                session_checks.missing_seal(root, BOT, guard, LIVE.denied)
                LIVE.denied(lambda: guard.verify_binding({**fixture.binding(socket), 'database': 'peer_test'}))
                manager.start(BOT, timeout=0)
                first = TRACKED.grant(BOT)
                code, body = TRACKED.submit(base, first, 'a' * 32, 'UPDATE items SET value=value WHERE id=1')
                TRACKED.worktrees.expect(code, 202, body)
                TRACKED.await_status(base, 'a' * 32, first, 'completed')
                destination = capture_with_peer(manager, root, key, guard, fixture.binding(socket), base)
                inspect_backup(root, destination)
                encryption(root, destination, key)
                changed_history(manager, root, key, guard, fixture.binding(socket))
                session_checks.changed(manager, root, key, guard, fixture.binding(socket), BOT, take, LIVE.denied)
                session_checks.replaced_lock(manager, root, key, guard, fixture.binding(socket), BOT, take, LIVE.denied)
                assert int(FIXTURE.command('show', FIXTURE.UNIT, '--property=MainPID', '--value').stdout) == pid
                changed_agent(manager, root, key, guard, fixture.binding(socket))
                command_path(manager, root, digest, key)
                target, target_socket = fixture.DB.start_server(root, 'target')
                try:
                    fixture.restore(root, destination, key, target_socket, head, '1' * 32)
                finally:
                    fixture.DB.stop_server(target)
                merge_checks.exercise(root, base, digest, destination, BOT, key, sys.modules[__name__])
                assert readiness.enabled(PEER)
                assert int(FIXTURE.command('show', FIXTURE.UNIT, '--property=MainPID', '--value').stdout) != pid
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('stopped journal backup: outcomes, isolation, encryption, tampering, resume and restore passed')


if __name__ == '__main__':
    main()
