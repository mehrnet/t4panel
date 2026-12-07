#!/usr/bin/env python3
"""Receive and restore a synthetic bot backup inside the isolated target zone."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, '/t4/scripts')
import t4panel_backup_bundle as backup


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, '/t4/scripts/' + filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


DB = module('backup_database_fixture', 'test-backup-mariadb.py')
TRANSFER = module('backup_transfer_fixture', 'test-backup-transfer.py')
RUNTIME = module('backup_runtime_fixture', 'test-backup-zone-runtime.py')


def receive(destination, pin):
    args = [sys.executable, '/t4/scripts/t4panel_backup_transfer_command.py', 'receive', '--bot-id', TRANSFER.BOT,
            '--source', TRANSFER.SOURCE, '--target', TRANSFER.TARGET, '--operation', TRANSFER.OPERATION,
            '--epoch', str(TRANSFER.EPOCH), '--key-file', '/credentials/backup.key', '--ca', '/credentials/ca.pem',
            '--certificate', '/credentials/server.pem', '--private-key', '/credentials/server.key',
            '--peer-sha256', pin, '--address', '0.0.0.0', '--port', '45679', '--timeout', '90',
            '--destination-dir', str(destination)]
    process = subprocess.Popen(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        ready = json.loads(process.stdout.readline())
        assert ready['listening'] and ready['port'] == 45679 and not ready['safeToActivate']
        print('T4_BACKUP_TARGET_READY', flush=True)
        output, error = process.communicate(timeout=100)
        if process.returncode:
            raise RuntimeError('target receive failed: ' + error)
        receipt = json.loads(output)
        assert receipt['stored'] and not receipt['safeToActivate']
        return Path(receipt['path'])
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=5)


def restore(root, bundle, socket):
    restored = root / 'restored'
    manifest = backup.restore_bundle(TRANSFER.BOT, bundle, '/credentials/backup.key', restored)
    assert manifest['database'] == 'source_db'
    tree = restored / 'tree'
    assert DB.command(['git', '-C', str(tree), 'rev-parse', 'HEAD']).stdout == (tree / 'expected-head').read_bytes()
    DB.command(['git', '-C', str(tree), 'fsck', '--full'])
    assert (tree / 'config.php').read_text() == '<?php return "modified private config";\n'
    assert (tree / 'secret.txt').read_text() == 'untracked private file\n'
    client = ['mariadb', '--no-defaults', f'--socket={socket}', '-uroot']
    DB.command(client + ['-e', 'CREATE DATABASE source_db CHARACTER SET utf8mb4'])
    DB.command(client + ['source_db'], input=(restored / 'database.sql').read_bytes())
    DB.command(client + ['source_db', '-e', "INSERT INTO items VALUES (3, 'target')"])
    sql = ('SELECT COUNT(*) FROM items; SELECT COUNT(*) FROM audit; SELECT COUNT(*) FROM item_view; '
           'SELECT HEX(payload) FROM binary_data; CALL item_count(@n); SELECT @n')
    result = DB.command(client + ['--batch', '--skip-column-names', 'source_db', '-e', sql]).stdout
    assert result.splitlines() == [b'3', b'3', b'3', b'00FF7F', b'3']
    rejected = subprocess.run(client + ['source_db', '-e', 'INSERT INTO children VALUES (11, 999)'], capture_output=True)
    assert rejected.returncode != 0
    RUNTIME.exercise(root, restored, tree, socket, client)


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0:
        raise RuntimeError('requires an isolated root target zone and certificate pin')
    private = Path('/tmp/zone-private')
    private.mkdir(mode=0o700)
    (private / 'target-only').write_text('target')
    private.chmod(0o711)
    assert not (private / 'source-only').exists()
    with tempfile.TemporaryDirectory(prefix='target-', dir=private) as name:
        root = Path(name)
        destination = root / 'incoming'
        destination.mkdir(mode=0o700)
        server, socket = DB.start_server(root, 'target')
        try:
            restore(root, receive(destination, sys.argv[1]), socket)
        finally:
            DB.stop_server(server)
    assert not (private / 'source-only').exists()
    print('T4_BACKUP_TARGET_VERIFIED', flush=True)


if __name__ == '__main__':
    main()
