#!/usr/bin/env python3
"""Capture and transfer synthetic paired recovery data from a disposable zone."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, '/t4/scripts')
import t4panel_recovery_capture as capture
import t4panel_backup_transfer as backup_transfer
from t4panel_legacy_transfer_credentials import tls_context


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, '/t4/scripts/' + filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


DB = module('backup_database_fixture', 'test-backup-mariadb.py')
PAIR = module('recovery_pair_fixture', 'test-recovery-pair.py')


def prepare(root, socket, *, stage_tree=None):
    client = ['mariadb', '--no-defaults', f'--socket={socket}', '-uroot']
    DB.create_database(client)
    tree = root / 'worktree'
    tree.mkdir(mode=0o700)
    DB.command(['git', 'init', '-q', str(tree)])
    (tree / 'config.php').write_text('original private config\n')
    DB.command(['git', '-C', str(tree), 'add', 'config.php'])
    DB.command(['git', '-C', str(tree), '-c', 'user.name=Fixture', '-c',
                'user.email=fixture@example.invalid', 'commit', '-qm', 'initial'])
    head = DB.command(['git', '-C', str(tree), 'rev-parse', 'HEAD']).stdout
    (tree / 'expected-head').write_bytes(head)
    (tree / 'config.php').write_text('modified private config\n')
    (tree / 'secret.txt').write_text('untracked private file\n')
    if stage_tree:
        tree = stage_tree(tree, client)
    journal = PAIR.WRITES.journal(root / 'journal')
    PAIR.WRITES.populate(journal, PAIR.WRITES.entry(PAIR.BOT, '1' * 32, 'completed', 7))
    PAIR.WRITES.populate(journal, PAIR.WRITES.entry(PAIR.BOT, '2' * 32, 'indeterminate', None))
    PAIR.WRITES.populate(journal, PAIR.WRITES.entry(PAIR.PEER, 'f' * 32, 'completed', 9))
    credentials = root / 'database.cnf'
    credentials.write_text(f'[client]\nuser=root\nsocket={socket}\n')
    credentials.chmod(0o600)
    destination = root / 'capture'
    result = capture.capture(PAIR.BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION,
                             '/credentials/backup.key', journal, PAIR.WRITES.UID, tree, 'source_db',
                             credentials, destination)
    assert result['captured'] and result['records'] == 2 and not result['sourceComplete']
    assert not result['safeToActivate']
    return client, destination


def interrupt(destination, address, pin):
    context = tls_context('/credentials/ca.pem', '/credentials/client.pem', '/credentials/client.key', server=False)
    with socket.create_connection((address, 45679), timeout=10) as connection:
        with context.wrap_socket(connection, server_hostname='zone.test') as secure:
            result = backup_transfer.send_backup(secure, destination / 'backup', PAIR.BOT, PAIR.SOURCE, PAIR.TARGET,
                                                  PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY, pin, timeout=30)
            assert result['stored'] and not result['safeToActivate']
            secure.sendall(struct.pack('!I', 100) + b'partial')


def send(destination, address, pin):
    args = [sys.executable, '/t4/scripts/transfer-recovery-pair.py', 'send', '--bot-id', PAIR.BOT,
            '--source', PAIR.SOURCE, '--target', PAIR.TARGET, '--operation', PAIR.OPERATION,
            '--epoch', str(PAIR.EPOCH), '--key-file', '/credentials/backup.key', '--ca', '/credentials/ca.pem',
            '--certificate', '/credentials/client.pem', '--private-key', '/credentials/client.key',
            '--peer-sha256', pin, '--address', address, '--port', '45679', '--timeout', '90',
            '--server-name', 'zone.test', '--capture-dir', str(destination)]
    interrupt(destination, address, pin)
    for _ in range(30):
        result = subprocess.run(args, text=True, capture_output=True, timeout=100)
        if result.returncode == 0:
            break
        time.sleep(0.25)
    else:
        raise RuntimeError('paired transfer did not recover after the interrupted connection')
    receipt = json.loads(result.stdout)
    assert receipt['stored'] and not receipt['safeToActivate']


def main():
    if len(sys.argv) != 3 or os.geteuid() != 0:
        raise RuntimeError('requires an isolated root source zone, address and pin')
    private = Path('/tmp/zone-private')
    private.mkdir(mode=0o700)
    (private / 'source-only').write_text('source')
    with tempfile.TemporaryDirectory(prefix='source-', dir=private) as name:
        root = Path(name)
        server, socket = DB.start_server(root, 'source')
        try:
            client, destination = prepare(root, socket)
            send(destination, sys.argv[1], sys.argv[2])
            assert DB.command(client + ['--batch', '--skip-column-names', 'source_db', '-e',
                                        'SELECT COUNT(*) FROM items']).stdout.strip() == b'2'
        finally:
            DB.stop_server(server)
    assert not (private / 'target-only').exists()
    print('T4_RECOVERY_SOURCE_VERIFIED', flush=True)


if __name__ == '__main__':
    main()
