#!/usr/bin/env python3
"""Restore a transferred full backup into separate disposable MariaDB state."""
import importlib.util
import os
from pathlib import Path
import tempfile

import t4panel_backup_bundle as backup


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


DB = module('backup_database_fixture', 'test-backup-mariadb.py')
TRANSFER = module('backup_transfer_fixture', 'test-backup-transfer.py')


def check_restore(root, source_socket, target_socket):
    client = ['mariadb', '--no-defaults', f'--socket={source_socket}', '-uroot']
    target = ['mariadb', '--no-defaults', f'--socket={target_socket}', '-uroot']
    DB.create_database(client)
    tree = root / 'worktree'
    tree.mkdir(mode=0o700)
    DB.command(['git', 'init', '-q', str(tree)])
    (tree / 'config.php').write_text('original private config\n')
    DB.command(['git', '-C', str(tree), 'add', 'config.php'])
    DB.command(['git', '-C', str(tree), '-c', 'user.name=Fixture', '-c',
                'user.email=fixture@example.invalid', 'commit', '-qm', 'initial'])
    original_head = DB.command(['git', '-C', str(tree), 'rev-parse', 'HEAD']).stdout
    (tree / 'config.php').write_text('modified private config\n')
    (tree / 'secret.txt').write_text('untracked private file\n')
    credentials, key = root / 'database.cnf', root / 'backup.key'
    credentials.write_text(f'[client]\nuser=root\nsocket={source_socket}\n')
    credentials.chmod(0o600)
    key.write_bytes(TRANSFER.KEY)
    key.chmod(0o600)
    archive = root / 'authenticated-backup'
    backup.create(TRANSFER.BOT, tree, 'source_db', credentials, key, archive)
    received = TRANSFER.transfer_fixture(root, archive)
    restored = root / 'restored'
    manifest = backup.restore_bundle(TRANSFER.BOT, received, key, restored)
    assert manifest['database'] == 'source_db'
    restored_tree = restored / 'tree'
    assert DB.command(['git', '-C', str(restored_tree), 'rev-parse', 'HEAD']).stdout == original_head
    DB.command(['git', '-C', str(restored_tree), 'fsck', '--full'])
    assert (restored_tree / 'config.php').read_text() == 'modified private config\n'
    assert (restored_tree / 'secret.txt').read_text() == 'untracked private file\n'
    DB.command(target + ['-e', 'CREATE DATABASE source_db CHARACTER SET utf8mb4'])
    DB.command(target + ['source_db'], input=(restored / 'database.sql').read_bytes())
    sql = ('SELECT COUNT(*) FROM items; SELECT COUNT(*) FROM item_view; '
           'SELECT HEX(payload) FROM binary_data; CALL item_count(@n); SELECT @n')
    result = DB.command(target + ['--batch', '--skip-column-names', 'source_db', '-e', sql]).stdout
    assert result.splitlines() == [b'2', b'2', b'00FF7F', b'2']
    rejected = DB.subprocess.run(target + ['source_db', '-e', 'INSERT INTO children VALUES (11, 999)'], capture_output=True)
    assert rejected.returncode != 0
    assert DB.command(client + ['--batch', '--skip-column-names', 'source_db', '-e',
                                'SELECT COUNT(*) FROM items']).stdout.strip() == b'2'


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root GitHub Actions runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-transferred-mariadb-') as name:
        root = Path(name)
        source, source_socket = DB.start_server(root, 'source')
        try:
            target, target_socket = DB.start_server(root, 'target')
            try:
                check_restore(root, source_socket, target_socket)
            finally:
                DB.stop_server(target)
        finally:
            DB.stop_server(source)
    print('transferred backup restored Git history, private files and MariaDB data into an isolated target')


if __name__ == '__main__':
    main()
