#!/usr/bin/env python3
"""Restore a paired synthetic backup and retained writes into disposable MariaDB."""
import importlib.util
import os
from pathlib import Path
import tempfile

import t4panel_backup_bundle as backup
import t4panel_recovery_pair_tls as transport
import t4panel_write_transfer as writes


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


DB = module('backup_database_fixture', 'test-backup-mariadb.py')
PAIR = module('recovery_pair_fixture', 'test-recovery-pair.py')


def restore(root, source_socket, target_socket):
    source = ['mariadb', '--no-defaults', f'--socket={source_socket}', '-uroot']
    target = ['mariadb', '--no-defaults', f'--socket={target_socket}', '-uroot']
    DB.create_database(source)
    tree = root / 'worktree'
    tree.mkdir(mode=0o700)
    DB.command(['git', 'init', '-q', str(tree)])
    (tree / 'config.php').write_text('private fixture\n')
    DB.command(['git', '-C', str(tree), 'add', 'config.php'])
    DB.command(['git', '-C', str(tree), '-c', 'user.name=Fixture', '-c',
                'user.email=fixture@example.invalid', 'commit', '-qm', 'initial'])
    head = DB.command(['git', '-C', str(tree), 'rev-parse', 'HEAD']).stdout
    (tree / 'config.php').write_text('modified private fixture\n')
    credentials, key = root / 'database.cnf', root / 'backup.key'
    credentials.write_text(f'[client]\nuser=root\nsocket={source_socket}\n')
    credentials.chmod(0o600)
    key.write_bytes(PAIR.KEY)
    key.chmod(0o600)
    bundle = root / 'backup'
    backup.create(PAIR.BOT, tree, 'source_db', credentials, key, bundle)
    data = PAIR.snapshot(root)
    certs, destination = root / 'certs', root / 'destination'
    certs.mkdir(mode=0o700)
    destination.mkdir(mode=0o700)
    server, client, pins = PAIR.BACKUP.TLS.certificates(certs)
    PAIR.stored(PAIR.exchange(server, client, pins, destination, bundle, data))
    verified, transferred = transport.verify_stored(destination, PAIR.BOT, PAIR.SOURCE, PAIR.TARGET,
                                                     PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    assert verified['verified'] and transferred == data and not verified['safeToActivate']
    restored = root / 'restored'
    backup.restore_bundle(PAIR.BOT, destination / f'backup-bundle-{PAIR.BOT}-{PAIR.OPERATION}', key, restored)
    assert DB.command(['git', '-C', str(restored / 'tree'), 'rev-parse', 'HEAD']).stdout == head
    assert (restored / 'tree' / 'config.php').read_text() == 'modified private fixture\n'
    DB.command(target + ['-e', 'CREATE DATABASE source_db CHARACTER SET utf8mb4'])
    DB.command(target + ['source_db'], input=(restored / 'database.sql').read_bytes())
    result = DB.command(target + ['--batch', '--skip-column-names', 'source_db', '-e',
                                  'SELECT COUNT(*) FROM items']).stdout.strip()
    assert result == b'2'
    journal = PAIR.WRITES.journal(root / 'target-journal')
    PAIR.WRITES.populate(journal, PAIR.WRITES.entry(PAIR.PEER, 'f' * 32, 'completed', 3))
    outcome = writes.import_journal(journal, PAIR.WRITES.UID, transferred, PAIR.BOT, PAIR.SOURCE, PAIR.TARGET,
                                    PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    assert outcome['imported'] == 2 and not outcome['safeToActivate']
    with PAIR.WRITES.Journal(journal, PAIR.WRITES.UID) as records:
        assert [item['status'] for item in records.records(PAIR.BOT)] == ['completed', 'indeterminate']
        assert records.records(PAIR.PEER)[0]['affectedRows'] == 3


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-recovery-pair-db-') as name:
        root = Path(name)
        source, source_socket = DB.start_server(root, 'source')
        try:
            target, target_socket = DB.start_server(root, 'target')
            try:
                restore(root, source_socket, target_socket)
            finally:
                DB.stop_server(target)
        finally:
            DB.stop_server(source)
    print('paired backup and write outcomes restored into separate disposable MariaDB state')


if __name__ == '__main__':
    main()
