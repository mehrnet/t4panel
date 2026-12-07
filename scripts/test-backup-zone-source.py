#!/usr/bin/env python3
"""Create and transmit a complete synthetic bot backup inside the source zone."""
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


def create_and_send(root, source_socket, address, pin):
    client = ['mariadb', '--no-defaults', f'--socket={source_socket}', '-uroot']
    DB.create_database(client)
    DB.command(client + ['-e', 'CREATE TABLE source_db.runtime_events (kind VARCHAR(20) NOT NULL)'])
    tree = root / 'worktree'
    tree.mkdir(mode=0o700)
    DB.command(['git', 'init', '-q', str(tree)])
    (tree / 'config.php').write_text('<?php return "original private config";\n')
    runtime = '''<?php
$config = require __DIR__ . '/config.php';
if ($config !== 'modified private config' || trim(file_get_contents(__DIR__ . '/secret.txt')) !== 'untracked private file') {
    http_response_code(500); exit('configuration missing');
}
$kind = PHP_SAPI === 'cli' ? ($argv[1] ?? 'cron') : 'webhook';
if ($kind === 'webhook' && ($_SERVER['REQUEST_METHOD'] !== 'POST'
    || (json_decode(file_get_contents('php://input'), true)['update_id'] ?? null) !== 42)) {
    http_response_code(400); exit('invalid update');
}
if (!in_array($kind, ['webhook', 'cron'], true)) { http_response_code(400); exit('invalid mode'); }
$socket = getenv('FIXTURE_DB_SOCKET') ?: '/run/mysqld/mysqld.sock';
$db = new mysqli('localhost', 'recovery', 'fixture', 'source_db', 0, $socket);
$statement = $db->prepare('INSERT INTO runtime_events(kind) VALUES (?)');
$statement->bind_param('s', $kind); $statement->execute();
if (file_put_contents(__DIR__ . '/runtime-output.log', $kind . "\\n", FILE_APPEND | LOCK_EX) === false) {
    http_response_code(500); exit('working tree is not writable');
}
echo 'restored runtime ok';
'''
    (tree / 'runtime.php').write_text(runtime)
    DB.command(['git', '-C', str(tree), 'add', 'config.php', 'runtime.php'])
    DB.command(['git', '-C', str(tree), '-c', 'user.name=Fixture', '-c',
                'user.email=fixture@example.invalid', 'commit', '-qm', 'initial'])
    head = DB.command(['git', '-C', str(tree), 'rev-parse', 'HEAD']).stdout
    (tree / 'expected-head').write_bytes(head)
    (tree / 'config.php').write_text('<?php return "modified private config";\n')
    (tree / 'secret.txt').write_text('untracked private file\n')
    credentials = root / 'database.cnf'
    credentials.write_text(f'[client]\nuser=root\nsocket={source_socket}\n')
    credentials.chmod(0o600)
    bundle = root / 'backup'
    backup.create(TRANSFER.BOT, tree, 'source_db', credentials, '/credentials/backup.key', bundle)
    args = [sys.executable, '/t4/scripts/t4panel_backup_transfer_command.py', 'send', '--bot-id', TRANSFER.BOT,
            '--source', TRANSFER.SOURCE, '--target', TRANSFER.TARGET, '--operation', TRANSFER.OPERATION,
            '--epoch', str(TRANSFER.EPOCH), '--key-file', '/credentials/backup.key', '--ca', '/credentials/ca.pem',
            '--certificate', '/credentials/client.pem', '--private-key', '/credentials/client.key',
            '--peer-sha256', pin, '--address', address, '--port', '45679', '--timeout', '90',
            '--server-name', 'zone.test', '--bundle-dir', str(bundle)]
    sent = subprocess.run(args, text=True, capture_output=True, timeout=100, check=True)
    receipt = json.loads(sent.stdout)
    assert receipt['stored'] and not receipt['safeToActivate']
    assert DB.command(client + ['--batch', '--skip-column-names', 'source_db', '-e',
                                'SELECT COUNT(*) FROM items']).stdout.strip() == b'2'
    assert DB.command(client + ['--batch', '--skip-column-names', 'source_db', '-e',
                                'SELECT COUNT(*) FROM runtime_events']).stdout.strip() == b'0'
    assert (tree / 'secret.txt').read_text() == 'untracked private file\n'


def main():
    if len(sys.argv) != 3 or os.geteuid() != 0:
        raise RuntimeError('requires an isolated root source zone, target address and certificate pin')
    private = Path('/tmp/zone-private')
    private.mkdir(mode=0o700)
    (private / 'source-only').write_text('source')
    assert not (private / 'target-only').exists()
    with tempfile.TemporaryDirectory(prefix='source-', dir=private) as name:
        root = Path(name)
        server, source_socket = DB.start_server(root, 'source')
        try:
            create_and_send(root, source_socket, sys.argv[1], sys.argv[2])
        finally:
            DB.stop_server(server)
    assert not (private / 'target-only').exists()
    print('T4_BACKUP_SOURCE_VERIFIED', flush=True)


if __name__ == '__main__':
    main()
