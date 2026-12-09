#!/usr/bin/env python3
"""Rehearse a full captured set into separate disposable target state."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import t4panel_recovery_workspace as workspace
from t4panel_recovery_workspace_verify import verify_workspace
import t4panel_write_transfer as writes
from t4panel_access_epoch import set_epoch
from t4panel_source_fence import prepare
from t4panel_update_intake import set_paused
from t4panel_update_snapshot_auth import restore_authenticated
from t4panel_update_store import InboxError, UpdateStore


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


INBOX = load('full_restore_inbox_fixture', 'test-live-recovery-inbox.py')
TRANSPORT = load('full_restore_transport_fixture', 'test-recovery-inbox-tls.py')
DB = load('full_restore_database_fixture', 'test-backup-mariadb.py')
COORD, LIVE, FIXTURE, TRACKED, PAIR = INBOX.COORD, INBOX.LIVE, INBOX.FIXTURE, INBOX.TRACKED, INBOX.PAIR
BOT, PEER = INBOX.BOT, INBOX.PEER


def command(args, **kwargs):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)


def prepare_tree(tree):
    command(['git', 'init', '-q', str(tree)])
    command(['git', '-C', str(tree), 'add', 'config.php'])
    command(['git', '-C', str(tree), '-c', 'user.name=Fixture', '-c',
             'user.email=fixture@example.invalid', 'commit', '-qm', 'initial'])
    head = command(['git', '-C', str(tree), 'rev-parse', 'HEAD']).stdout
    (tree / 'config.php').write_text('modified private fixture\n')
    (tree / 'secret.txt').write_text('untracked private fixture\n')
    return head


def transfer(paths):
    certs, target = paths[3] / 'restore-certs', paths[3] / 'restore-transfer'
    certs.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    server, client, pins = TRANSPORT.TLS.certificates(certs)
    result = TRANSPORT.exchange(server, client, pins, target, paths[3] / 'full-set')
    received = TRANSPORT.stored(result)
    assert INBOX.verify(received)['inboxTotal'] == 2
    return received


def restore_tree_and_sql(prepared, socket, expected_head):
    destination = prepared / 'restored'
    tree = destination / 'tree'
    assert command(['git', '-C', str(tree), 'rev-parse', 'HEAD']).stdout == expected_head
    command(['git', '-C', str(tree), 'fsck', '--full'])
    assert (tree / 'config.php').read_text() == 'modified private fixture\n'
    assert (tree / 'secret.txt').read_text() == 'untracked private fixture\n'
    client = ['mariadb', '--no-defaults', f'--socket={socket}', '-uroot']
    command(client + ['-e', 'CREATE DATABASE fence_test'])
    with (destination / 'database.sql').open('rb') as sql:
        command(client + ['fence_test'], stdin=sql)
    value = command(client + ['--batch', '--skip-column-names', 'fence_test', '-e',
                              'SELECT value FROM items WHERE id=1']).stdout.strip()
    assert value == b'saved'


def restore_journal(root, prepared):
    journal = FIXTURE.WRITES.journal(root / 'target-journal')
    FIXTURE.WRITES.populate(journal, FIXTURE.WRITES.entry(PEER, 'f' * 32, 'completed', 3))
    data = (prepared / 'journal.json').read_bytes()
    result = writes.import_journal(journal, FIXTURE.WRITES.UID, data, BOT, PAIR.SOURCE, PAIR.TARGET,
                                   PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    assert result['imported'] == 1 and not result['safeToActivate']
    with FIXTURE.WRITES.Journal(journal, FIXTURE.WRITES.UID) as records:
        assert [(entry['operationId'], entry['status']) for entry in records.records(BOT)] == [('d' * 32, 'completed')]
        assert records.records(PEER)[0]['affectedRows'] == 3


def restore_inbox(root, received, prepared):
    life, inbox = root / 'target-life', root / 'target-inbox'
    life.mkdir(mode=0o755)
    inbox.mkdir(mode=0o700)
    manager, readiness, _runtime, _locks = TRACKED.fixture.lifecycle.fixture(life)
    manager.stop(BOT, timeout=0)
    set_paused(BOT, inbox, True)
    tag = json.loads((received / 'set.json').read_bytes())['inboxTag']
    result = restore_authenticated(BOT, prepared / 'inbox', inbox, manager, PAIR.OPERATION, PAIR.KEY, tag)
    assert result['restored'] and result['total'] == 2
    store = UpdateStore(BOT, inbox)
    try:
        assert store.stats() == {'total': 2, 'queued': 1, 'leased': 1}
        assert [item['updateId'] for item in store.uncertain()] == [10]
        assert not store.enqueue({'update_id': 5})
        try:
            store.enqueue({'update_id': 5, 'message': {'text': 'different'}})
        except InboxError:
            pass
        else:
            raise AssertionError('restored completion receipt accepted conflicting content')
    finally:
        store.close()
    assert manager.state(BOT)['state'] == 'stopped' and readiness.enabled(PEER)


def prepare_workspace_fixture(received, root, key, *, fault=lambda _stage: None):
    return workspace.prepare_workspace(received, root, BOT, PAIR.SOURCE, PAIR.TARGET,
                                       PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY, key, fault=fault)


def verify(received, prepared):
    return verify_workspace(prepared, received, BOT, PAIR.SOURCE, PAIR.TARGET,
                            PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)


def crash_preparation(received, root, key, boundary):
    parent = root / ('crash-' + boundary)
    parent.mkdir(mode=0o700)
    child = os.fork()
    if child == 0:
        def stop(stage):
            if stage == boundary:
                os._exit(73)
        try:
            prepare_workspace_fixture(received, parent, key, fault=stop)
        except BaseException:
            os._exit(74)
        os._exit(75)
    _, status = os.waitpid(child, 0)
    assert os.waitstatus_to_exitcode(status) == 73
    stage, final = (parent / name for name in workspace.names(BOT, PAIR.OPERATION))
    assert stage.is_dir()
    observed = workspace.inspect_workspace(received, parent, BOT, PAIR.SOURCE, PAIR.TARGET,
                                           PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    if boundary == 'after_publish':
        assert final.is_dir() and not list(stage.iterdir())
        assert observed['state'] == 'published-with-staging' and observed['verified']
        assert prepare_workspace_fixture(received, parent, key)['reused'] and verify(received, final)['verified']
    else:
        assert not final.exists()
        assert observed['state'] == ('staged' if boundary == 'ready_sealed' else 'interrupted')
        assert observed['verified'] == (boundary == 'ready_sealed')
        if boundary == 'ready_sealed':
            journal = stage / 'tree' / 'journal.json'
            original = journal.read_bytes()
            journal.write_bytes(original + b'changed')
            try:
                LIVE.denied(lambda: prepare_workspace_fixture(received, parent, key))
                assert not final.exists()
            finally:
                journal.write_bytes(original)
            assert prepare_workspace_fixture(received, parent, key)['resumed']
            assert not stage.exists() and verify(received, final)['verified']
        else:
            LIVE.denied(lambda: prepare_workspace_fixture(received, parent, key))


def tamper_checks(received, prepared):
    for path in (prepared / 'ready.json', prepared / 'journal.json',
                 prepared / 'inbox' / f'updates-{BOT}.sqlite3', prepared / 'restored' / 'database.sql',
                 prepared / 'restored' / 'tree' / 'config.php'):
        original = path.read_bytes()
        before = path.stat()
        path.write_bytes(original + b'changed')
        try:
            LIVE.denied(lambda: verify(received, prepared))
        finally:
            path.write_bytes(original)
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    extra = prepared / 'inbox' / 'unexpected'
    extra.touch()
    try:
        LIVE.denied(lambda: verify(received, prepared))
    finally:
        extra.unlink()
    assert verify(received, prepared)['verified']


def command_checks(received, root, key):
    parent = root / 'command-root'
    parent.mkdir(mode=0o700)
    base = [sys.executable, str(Path(__file__).with_name('transfer-recovery-pair.py'))]
    common = ['--bot-id', BOT, '--source', PAIR.SOURCE, '--target', PAIR.TARGET,
              '--epoch', str(PAIR.EPOCH), '--operation', PAIR.OPERATION, '--key-file', str(key),
              '--capture-dir', str(received), '--workspace-dir', str(parent)]
    result = json.loads(command(base + ['prepare-workspace'] + common).stdout)
    assert result['prepared'] and result['verified'] and not result['safeToActivate']
    assert json.loads(command(base + ['verify-workspace'] + common).stdout)['verified']
    inspected = json.loads(command(base + ['inspect-workspace'] + common).stdout)
    assert inspected['state'] == 'published' and inspected['verified']


def prepare_checks(received, root, key):
    parent = root / 'prepared-root'
    parent.mkdir(mode=0o700)
    LIVE.denied(lambda: workspace.prepare_workspace(received, parent, BOT, PAIR.SOURCE, PAIR.TARGET,
                                                    PAIR.EPOCH + 1, PAIR.OPERATION, PAIR.KEY, key))
    result = prepare_workspace_fixture(received, parent, key)
    assert result['prepared'] and result['verified'] and not result['reused']
    assert not result['safeToActivate'] and not result['sqlImported'] and not result['telegramStateIncluded']
    assert result['filesystemMetadataRecorded'] and not result['metadataApplied']
    prepared = Path(result['path'])
    assert prepared.stat().st_uid == 0 and prepared.stat().st_mode & 0o777 == 0o700
    assert prepare_workspace_fixture(received, parent, key)['reused']
    LIVE.denied(lambda: verify_workspace(prepared, received, PEER, PAIR.SOURCE, PAIR.TARGET,
                                         PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY))
    command_checks(received, root, key)
    for boundary in ('stage_created', 'backup_restored', 'journal_copied', 'inbox_restored',
                     'ready_sealed', 'after_publish'):
        crash_preparation(received, root, key, boundary)
    tamper_checks(received, prepared)
    return prepared


def exercise(root, source_socket, target_socket, binary, digest):
    paths = LIVE.inputs(root, source_socket)
    expected_head = prepare_tree(paths[0])
    with FIXTURE.agent(root, binary, source_socket, access_roots=True) as (base, pid):
        token = COORD.grant(BOT, 1)
        code, body = TRACKED.submit(base, token, 'd' * 32, "UPDATE items SET value='saved' WHERE id=1")
        TRACKED.worktrees.expect(code, 202, body)
        assert TRACKED.await_status(base, 'd' * 32, token, 'completed')['affectedRows'] == 1
        COORD.peer_write(base)
        manager, _routes, _runtime, _locks = TRACKED.fixture.lifecycle.fixture(root / 'source-life')
        manager.stop(BOT, timeout=0)
        prepare(manager, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY,
                root / 'gate', root / 'fences', root / 'inbox', root / 'epochs', 1)
        result = INBOX.capture(manager, root, digest, paths, 'full-set')
        assert result['captured'] and result['inboxIncluded'] and not result['safeToActivate']
        received = transfer(paths)
        COORD.reject(lambda: INBOX.full.verify_set(received, BOT, PAIR.SOURCE, PAIR.TARGET,
                                                   PAIR.EPOCH, PAIR.OPERATION, b'x' * 32),
                     ValueError, 'receipt authentication failed')
        prepared = prepare_checks(received, root, paths[2])
        restore_tree_and_sql(prepared, target_socket, expected_head)
        restore_journal(root, prepared)
        restore_inbox(root, received, prepared)
        assert int(FIXTURE.command('show', FIXTURE.UNIT, '--property=MainPID', '--value').stdout) == pid


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4-full-restore-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        FIXTURE.WRITES.journal(root / 'journal')
        FIXTURE.fences(root / 'fences')
        for directory in ('gate', 'epochs', 'inbox', 'source-life'):
            (root / directory).mkdir(mode=0o755)
        for bot in (BOT, PEER):
            set_epoch(bot, root / 'epochs', None, 1)
        INBOX.setup_inbox(root)
        source, source_socket, _client = TRACKED.fixture.start_database(root)
        try:
            target, target_socket = DB.start_server(root, 'target')
            try:
                exercise(root, source_socket, target_socket, binary, digest)
            finally:
                DB.stop_server(target)
        finally:
            source.terminate()
            source.wait(timeout=15)
    print('full recovery set restored Git, MariaDB, retained writes and update outcomes in isolated target state')


if __name__ == '__main__':
    main()
