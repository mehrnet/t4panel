#!/usr/bin/env python3
"""Restore a paired backup and retry a real agent write against fresh MariaDB."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import t4panel_backup_bundle as backup
import t4panel_recovery_capture as capture
import t4panel_recovery_pair_tls as transport
import t4panel_write_transfer as writes


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


PAIR = module('recovery_pair_fixture', 'test-recovery-pair.py')
TRACKED = module('tracked_write_fixture', 'test-tracked-write-http.py')
DB = module('backup_database_fixture', 'test-backup-mariadb.py')
OP = 'a' * 32
SQL = 'UPDATE items SET value=CAST(value AS UNSIGNED)+1 WHERE id=1'


def run_agent(binary, root, socket_path, callback):
    process, log, base = TRACKED.start(binary, root, socket_path, [PAIR.BOT, PAIR.PEER])
    try:
        return callback(base)
    finally:
        process.terminate()
        process.wait(timeout=10)
        log.close()


def source_write(binary, root, socket_path, client, capture_args):
    subprocess.run(client + ['-e', "UPDATE fence_test.items SET value='0' WHERE id=1"], check=True)
    grant = TRACKED.grant(PAIR.BOT)
    def submit(base):
        code, body = TRACKED.submit(base, grant, OP, SQL)
        TRACKED.worktrees.expect(code, 202, body)
        assert TRACKED.await_status(base, OP, grant, 'completed')['affectedRows'] == 1
        try:
            with capture.Journal(root / 'journal', PAIR.WRITES.UID):
                raise AssertionError('running agent did not hold the journal lock')
        except BlockingIOError:
            pass
        active = subprocess.run(capture_args, capture_output=True, text=True, timeout=30)
        assert active.returncode != 0
    run_agent(binary, root, socket_path, submit)
    assert TRACKED.query_value(client) == '1'
    assert not Path(capture_args[-1]).exists()


def capture_command(root, journal, socket_path):
    private = root / 'private'
    private.mkdir(mode=0o700)
    tree = private / 'worktree'
    tree.mkdir(mode=0o700)
    (tree / 'config.php').write_text('private synthetic config\n')
    credentials, key = private / 'database.cnf', private / 'backup.key'
    credentials.write_text(f'[client]\nuser=root\nsocket={socket_path}\n')
    credentials.chmod(0o600)
    key.write_bytes(PAIR.KEY)
    key.chmod(0o600)
    result = private / 'captured'
    command = [sys.executable, str(Path(capture.__file__).with_name('transfer-recovery-pair.py')), 'capture',
               '--bot-id', PAIR.BOT, '--source', PAIR.SOURCE, '--target', PAIR.TARGET, '--epoch', str(PAIR.EPOCH),
               '--operation', PAIR.OPERATION, '--key-file', str(key), '--journal', str(journal),
               '--agent-user', 'nobody', '--worktree', str(tree), '--database', 'fence_test',
               '--database-credentials', str(credentials), '--destination', str(result)]
    return command, result, key


def transfer_and_restore(root, captured, key, target_client):
    snapshot, receipt = capture.verify_capture(captured, PAIR.BOT, PAIR.SOURCE, PAIR.TARGET,
                                               PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    certs, destination = root / 'certs', root / 'received'
    certs.mkdir(mode=0o700)
    destination.mkdir(mode=0o700)
    server, client, pins = PAIR.BACKUP.TLS.certificates(certs)
    sent = PAIR.BACKUP.TLS.exchange(server, client,
        lambda secure: transport.send_pair(secure, captured / 'backup', snapshot, PAIR.BOT, PAIR.SOURCE, PAIR.TARGET,
                                           PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY, pins[0], timeout=10, prepared=receipt),
        lambda secure: transport.receive_pair(secure, destination, PAIR.BOT, PAIR.SOURCE, PAIR.TARGET,
                                              PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY, pins[1], timeout=10))
    PAIR.stored(sent)
    result, restored_snapshot = transport.verify_stored(destination, PAIR.BOT, PAIR.SOURCE, PAIR.TARGET,
                                                         PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    assert result['verified'] and not result['safeToActivate'] and restored_snapshot == snapshot
    restored = root / 'restored'
    backup.restore_bundle(PAIR.BOT, destination / f'backup-bundle-{PAIR.BOT}-{PAIR.OPERATION}', key, restored)
    DB.command(target_client + ['-e', 'DROP DATABASE fence_test; CREATE DATABASE fence_test'])
    DB.command(target_client + ['fence_test'], input=(restored / 'database.sql').read_bytes())
    assert (restored / 'tree' / 'config.php').read_text() == 'private synthetic config\n'
    return restored_snapshot


def target_retry(binary, root, socket_path, client, snapshot):
    PAIR.WRITES.populate(root / 'journal', PAIR.WRITES.entry(PAIR.PEER, 'f' * 32, 'completed', 4))
    result = writes.import_journal(root / 'journal', PAIR.WRITES.UID, snapshot, PAIR.BOT, PAIR.SOURCE,
                                   PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    assert result['imported'] == 1 and not result['safeToActivate']
    grant, peer = TRACKED.grant(PAIR.BOT), TRACKED.grant(PAIR.PEER)
    def retry(base):
        assert TRACKED.read(base, PAIR.BOT, OP, grant)['status'] == 'completed'
        code, body = TRACKED.submit(base, grant, OP, SQL)
        TRACKED.worktrees.expect(code, 202, body)
        assert json.loads(body)['status'] == 'completed' and TRACKED.query_value(client) == '1'
        code, body = TRACKED.submit(base, grant, OP, 'DELETE FROM items')
        TRACKED.worktrees.expect(code, 409, body)
        assert TRACKED.read(base, PAIR.PEER, 'f' * 32, peer)['affectedRows'] == 4
        TRACKED.read(base, PAIR.PEER, 'f' * 32, grant, 401)
    run_agent(binary, root, socket_path, retry)


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent binary')
    with tempfile.TemporaryDirectory(prefix='t4-recovery-pair-agent-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        source, target = root / 'source', root / 'target'
        for directory in (source, target):
            directory.mkdir(mode=0o755)
            PAIR.WRITES.journal(directory / 'journal')
        source_server, source_socket, source_client = TRACKED.fixture.start_database(source)
        try:
            target_server, target_socket, target_client = TRACKED.fixture.start_database(target)
            try:
                command, captured, key = capture_command(root, source / 'journal', source_socket)
                source_write(binary, source, source_socket, source_client, command)
                result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=True)
                outcome = json.loads(result.stdout)
                assert outcome['captured'] and outcome['records'] == 1 and not outcome['sourceComplete']
                assert not outcome['safeToActivate']
                repeated = subprocess.run(command, capture_output=True, text=True, timeout=60)
                assert repeated.returncode != 0
                restored = transfer_and_restore(root, captured, key, target_client)
                target_retry(binary, target, target_socket, target_client, restored)
                assert TRACKED.query_value(source_client) == '1'
            finally:
                target_server.terminate(); target_server.wait(timeout=15)
        finally:
            source_server.terminate(); source_server.wait(timeout=15)
    print('paired restore preserved real agent operation outcomes and prevented duplicate database writes')


if __name__ == '__main__':
    main()
