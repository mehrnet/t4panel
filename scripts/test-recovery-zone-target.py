#!/usr/bin/env python3
"""Receive and restore synthetic paired recovery data on a disposable zone."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, '/t4/scripts')
import t4panel_backup_bundle as backup
import t4panel_recovery_pair_tls as transport
import t4panel_write_transfer as writes


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, '/t4/scripts/' + filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


DB = module('backup_database_fixture', 'test-backup-mariadb.py')
PAIR = module('recovery_pair_fixture', 'test-recovery-pair.py')


def receive(destination, pin):
    args = [sys.executable, '/t4/scripts/transfer-recovery-pair.py', 'receive', '--bot-id', PAIR.BOT,
            '--source', PAIR.SOURCE, '--target', PAIR.TARGET, '--operation', PAIR.OPERATION,
            '--epoch', str(PAIR.EPOCH), '--key-file', '/credentials/backup.key', '--ca', '/credentials/ca.pem',
            '--certificate', '/credentials/server.pem', '--private-key', '/credentials/server.key',
            '--peer-sha256', pin, '--address', '0.0.0.0', '--port', '45679', '--timeout', '90',
            '--destination-dir', str(destination)]
    for attempt in range(2):
        process = subprocess.Popen(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            ready = json.loads(process.stdout.readline())
            assert ready['listening'] and ready['port'] == 45679 and not ready['safeToActivate']
            if attempt == 0:
                print('T4_BACKUP_TARGET_READY', flush=True)
            output, error = process.communicate(timeout=100)
            if attempt == 0:
                assert process.returncode != 0
                assert (destination / f'backup-bundle-{PAIR.BOT}-{PAIR.OPERATION}').is_dir()
                assert not (destination / f'recovery-pair-{PAIR.BOT}-{PAIR.OPERATION}').exists()
            else:
                if process.returncode:
                    raise RuntimeError('paired receive failed: ' + error)
                receipt = json.loads(output)
                assert receipt['stored'] and not receipt['safeToActivate']
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)


def restore(root, destination, socket):
    result, snapshot = transport.verify_stored(destination, PAIR.BOT, PAIR.SOURCE, PAIR.TARGET,
                                                PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    assert result['verified'] and not result['safeToActivate'] and PAIR.PEER.encode() not in snapshot
    restored = root / 'restored'
    bundle = destination / f'backup-bundle-{PAIR.BOT}-{PAIR.OPERATION}'
    backup.restore_bundle(PAIR.BOT, bundle, '/credentials/backup.key', restored)
    tree = restored / 'tree'
    assert DB.command(['git', '-C', str(tree), 'rev-parse', 'HEAD']).stdout == (tree / 'expected-head').read_bytes()
    DB.command(['git', '-C', str(tree), 'fsck', '--full'])
    assert (tree / 'config.php').read_text() == 'modified private config\n'
    assert (tree / 'secret.txt').read_text() == 'untracked private file\n'
    client = ['mariadb', '--no-defaults', f'--socket={socket}', '-uroot']
    DB.command(client + ['-e', 'CREATE DATABASE source_db CHARACTER SET utf8mb4'])
    DB.command(client + ['source_db'], input=(restored / 'database.sql').read_bytes())
    result = DB.command(client + ['--batch', '--skip-column-names', 'source_db', '-e',
                                  'SELECT COUNT(*) FROM items; SELECT HEX(payload) FROM binary_data']).stdout
    assert result.splitlines() == [b'2', b'00FF7F']
    journal = PAIR.WRITES.journal(root / 'target-journal')
    PAIR.WRITES.populate(journal, PAIR.WRITES.entry(PAIR.PEER, 'f' * 32, 'completed', 3))
    outcome = writes.import_journal(journal, PAIR.WRITES.UID, snapshot, PAIR.BOT, PAIR.SOURCE, PAIR.TARGET,
                                    PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    assert outcome['imported'] == 2 and not outcome['safeToActivate']
    with PAIR.WRITES.Journal(journal, PAIR.WRITES.UID) as records:
        assert [(item['status'], item['affectedRows']) for item in records.records(PAIR.BOT)] == [
            ('completed', 7), ('indeterminate', None)]
        assert records.records(PAIR.PEER)[0]['affectedRows'] == 3


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0:
        raise RuntimeError('requires an isolated root target zone and pin')
    private = Path('/tmp/zone-private')
    private.mkdir(mode=0o700)
    (private / 'target-only').write_text('target')
    assert not (private / 'source-only').exists()
    with tempfile.TemporaryDirectory(prefix='target-', dir=private) as name:
        root = Path(name)
        destination = root / 'incoming'
        destination.mkdir(mode=0o700)
        server, socket = DB.start_server(root, 'target')
        try:
            receive(destination, sys.argv[1])
            restore(root, destination, socket)
        finally:
            DB.stop_server(server)
    assert not (private / 'source-only').exists()
    print('T4_RECOVERY_TARGET_VERIFIED', flush=True)


if __name__ == '__main__':
    main()
