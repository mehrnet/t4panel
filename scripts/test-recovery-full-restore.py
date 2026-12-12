#!/usr/bin/env python3
"""Rehearse a full captured set into separate disposable target state."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile

from test_recovery_workspace_fixture import prepare_checks
from test_recovery_mapped_fixture import mapped_checks
from test_recovery_complete_fixture import checks as complete_checks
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
CLOSED = load('full_restore_closed_fixture', 'test-recovery-closed-capture.py')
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
    destination = prepared / 'restored' if (prepared / 'restored').is_dir() else prepared
    tree = destination / 'tree'
    git = ['git', '-c', f'safe.directory={tree}', '-C', str(tree)]
    assert command(git + ['rev-parse', 'HEAD']).stdout == expected_head
    command(git + ['fsck', '--full'])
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


def coordinated_package(manager, root, digest, paths):
    from t4panel_recovery_closed_tls import receive_closed, send_closed
    context = root / 'coordinated-restore'
    context.mkdir(mode=0o700)
    telegram = CLOSED.setup_telegram(context, manager)
    CLOSED.set_closure(manager, telegram[3])
    result = CLOSED.take(manager, root, digest, paths, telegram, 'closed-set')
    assert result['captured'] and result['telegramStateIncluded'] and not result['safeToActivate']
    report = CLOSED.verify(paths[3] / 'closed-set', *CLOSED.COMMON, CLOSED.TOKEN)
    assert report['sessionStateIncluded'] and not report['safeToActivate']
    certs, target = context / 'certs', context / 'incoming'
    certs.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    server, client, pins = TRANSPORT.TLS.certificates(certs)
    common = (BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY, CLOSED.TOKEN)
    sent, received = TRANSPORT.TLS.exchange(server, client,
        lambda secure: send_closed(secure, paths[3] / 'closed-set', *common, pins[0], timeout=10),
        lambda secure: receive_closed(secure, target, *common, pins[1], timeout=10))
    if isinstance(sent, Exception) or isinstance(received, Exception):
        raise RuntimeError('coordinated encrypted recovery transfer failed')
    assert sent['stored'] and received['stored'] and not received['safeToActivate']
    report = CLOSED.verify(Path(received['path']), *CLOSED.COMMON, CLOSED.TOKEN)
    assert report['sessionStateIncluded'] and not report['safeToActivate']
    package = CLOSED.commands(paths, telegram, context, captured=Path(received['path']))
    from t4panel_telegram_state_snapshot import restore_staged
    archive = package / 'telegram' / f'telegram-state-{BOT}-{PAIR.OPERATION}.tar.gz'
    tag = json.loads((package / 'complete.json').read_bytes())['telegramTag']
    staged = context / f'telegram-state-{BOT}-{PAIR.OPERATION}'
    assert restore_staged(BOT, CLOSED.TOKEN, PAIR.OPERATION, PAIR.KEY, tag, archive, staged)['staged']
    assert (staged / 'tree' / 'td.binlog').read_bytes() == b'synthetic closed Telegram state'
    return package


def provision_sessions(root):
    sessions, seals = root / 'sessions', root / 'session-seals'
    sessions.mkdir(mode=0o700)
    seals.mkdir(mode=0o700)
    account = pwd.getpwnam('nobody')
    os.chown(sessions, account.pw_uid, account.pw_gid)
    for bot in (BOT, PEER):
        CLOSED.SESSION_PROVISION.provision(sessions, bot, account.pw_uid, account.pw_gid, seals=seals)
    (sessions / (BOT + '.cutoff')).write_text('123 456\n')
    return sessions


def exercise(root, source_socket, target_socket, binary, digest):
    TRACKED.ZONE = PAIR.SOURCE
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
        mapped = mapped_checks(received, root, paths[2])
        complete_checks(received, root, paths[2])
        assert int(FIXTURE.command('show', FIXTURE.UNIT, '--property=MainPID', '--value').stdout) == pid
    sessions = provision_sessions(root)
    with FIXTURE.agent(root, binary, source_socket, access_roots=True, session_root=sessions) as (_base, pid):
        COORD.reject(lambda: INBOX.capture(manager, root, digest, paths, 'missing-session'),
                     RuntimeError, 'session revocation state is not included')
        assert not (paths[3] / 'missing-session').exists()
        package = coordinated_package(manager, root, digest, paths)
        complete_mapped = package / 'workspace' / mapped.name
        restore_tree_and_sql(complete_mapped, target_socket, expected_head)
        restore_journal(root, complete_mapped)
        restore_inbox(root, package / 'source', complete_mapped)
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
