#!/usr/bin/env python3
"""Receive and restore synthetic closed recovery data on a disposable zone."""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import sqlite3
import subprocess
import sys
import tempfile

sys.path.insert(0, '/t4/scripts')
from t4panel_recovery_closed_verify import verify
from t4panel_telegram_state_snapshot import restore_staged
import t4panel_write_transfer as writes


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, '/t4/scripts/' + filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


SOURCE = module('closed_source_fixture', 'test-recovery-closed-zone-source.py')
DB, PAIR, TOKEN, COMMON = SOURCE.DB, SOURCE.PAIR, SOURCE.TOKEN, SOURCE.COMMON


def receive(destination, config, pin, common=COMMON, credentials=Path('/credentials')):
    bot, source, target, epoch, operation, _ = common
    args = [sys.executable, '/t4/scripts/transfer-recovery-pair.py', 'receive-closed-complete',
            '--bot-id', bot, '--source', source, '--target', target,
            '--operation', operation, '--epoch', str(epoch), '--key-file', '/credentials/backup.key',
            '--ca', str(credentials / 'ca.pem'), '--certificate', str(credentials / 'server.pem'),
            '--private-key', str(credentials / 'server.key'), '--peer-sha256', pin, '--address', '0.0.0.0',
            '--port', '45679', '--timeout', '90', '--destination-dir', str(destination),
            '--webhook-config-dir', str(config)]
    for attempt in range(2):
        process = subprocess.Popen(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            ready = json.loads(process.stdout.readline())
            assert ready['listening'] and ready['port'] == 45679 and not ready['safeToActivate']
            if attempt == 0:
                print('T4_BACKUP_TARGET_READY', flush=True)
            output, error = process.communicate(timeout=100)
            assert TOKEN not in output + error
            if attempt == 0:
                assert process.returncode != 0
                assert not (destination / f'closed-recovery-{bot}-{operation}').exists()
            else:
                if process.returncode:
                    raise RuntimeError('closed receive failed: ' + error)
                assert json.loads(output)['stored'] and not json.loads(output)['safeToActivate']
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)


def prepare(root, captured, config, identity=COMMON, *, tenant_owned=False):
    bot, source, target, epoch, operation, _ = identity
    import t4panel_recovery_workspace_command as workspace_command
    workspace = root / 'workspace'
    workspace.mkdir(mode=0o700)
    tenant = pwd.getpwnam('t4b' + PAIR.BOT)
    mapping = workspace / 'mapping.json'
    mapping.write_text(json.dumps({'schema': 1, 'users': {str(tenant.pw_uid if tenant_owned else 0): tenant.pw_uid},
                                   'groups': {str(tenant.pw_gid if tenant_owned else 0): tenant.pw_gid}}))
    mapping.chmod(0o600)
    base = [sys.executable, '/t4/scripts/transfer-recovery-pair.py']
    common = ['--bot-id', bot, '--source', source, '--target', target,
              '--operation', operation, '--epoch', str(epoch), '--key-file', '/credentials/backup.key',
              '--webhook-config-dir', str(config), '--workspace-dir', str(workspace)]
    arguments = ['prepare-from-closed'] + common + ['--capture-dir', str(captured), '--mapping-file', str(mapping)]
    parser = module('recovery_command', 'transfer-recovery-pair.py').argument_parser()
    observed = workspace_command.run(parser.parse_args(arguments), PAIR.KEY)
    assert observed['telegramStateIncluded'] and observed['sessionStateIncluded']
    result = DB.command(base + arguments)
    package = Path(json.loads(result.stdout)['path'])
    observation = json.loads(DB.command(base + ['check-complete-target'] + common).stdout)
    assert observation['tenantIdentityObserved'] and observation['telegramStateIncluded']
    assert observation['sessionStateIncluded']
    assert not observation['serviceStateVerified'] and not observation['safeToActivate']
    return package


def restore(root, package, socket_path):
    session = json.loads((package / 'session.json').read_bytes())
    assert (session['cutoff'], session['latestIssued']) == (123, 456)
    mapped = package / 'workspace' / f'mapped-recovery-{PAIR.BOT}-{PAIR.OPERATION}'
    tree = mapped / 'tree'
    git = ['git', '-c', f'safe.directory={tree}', '-C', str(tree)]
    assert DB.command(git + ['rev-parse', 'HEAD']).stdout == (tree / 'expected-head').read_bytes()
    DB.command(git + ['fsck', '--full'])
    assert (tree / 'config.php').read_text() == 'modified private config\n'
    assert (tree / 'secret.txt').read_text() == 'untracked private file\n'
    client = ['mariadb', '--no-defaults', f'--socket={socket_path}', '-uroot']
    DB.command(client + ['-e', 'CREATE DATABASE source_db CHARACTER SET utf8mb4'])
    DB.command(client + ['source_db'], input=(mapped / 'database.sql').read_bytes())
    result = DB.command(client + ['--batch', '--skip-column-names', 'source_db', '-e',
                                  'SELECT COUNT(*) FROM items; SELECT HEX(payload) FROM binary_data']).stdout
    assert result.splitlines() == [b'2', b'00FF7F']
    journal = PAIR.WRITES.journal(root / 'target-journal')
    PAIR.WRITES.populate(journal, PAIR.WRITES.entry(PAIR.PEER, 'f' * 32, 'completed', 3))
    result = writes.import_journal(journal, PAIR.WRITES.UID, (mapped / 'journal.json').read_bytes(), *COMMON)
    assert result['imported'] == 2 and not result['safeToActivate']
    with PAIR.WRITES.Journal(journal, PAIR.WRITES.UID) as records:
        assert [item['status'] for item in records.records(PAIR.BOT)] == ['completed', 'indeterminate']
        assert records.records(PAIR.PEER)[0]['affectedRows'] == 3
    database = mapped / 'inbox' / f'updates-{PAIR.BOT}.sqlite3'
    with sqlite3.connect(database.as_uri() + '?mode=ro&immutable=1', uri=True) as db:
        assert db.execute('SELECT update_id FROM receipts').fetchall() == [(5,)]
        assert db.execute('SELECT update_id,state FROM updates ORDER BY update_id').fetchall() == [(10, 'leased'), (11, 'queued')]
    archive = package / 'telegram' / f'telegram-state-{PAIR.BOT}-{PAIR.OPERATION}.tar.gz'
    tag = json.loads((package / 'complete.json').read_bytes())['telegramTag']
    staging = root / 'telegram-staging'
    staging.mkdir(mode=0o700)
    target = staging / f'telegram-state-{PAIR.BOT}-{PAIR.OPERATION}'
    assert restore_staged(PAIR.BOT, TOKEN, PAIR.OPERATION, PAIR.KEY, tag, archive, target)['staged']
    assert (target / 'tree' / 'td.binlog').read_bytes() == b'synthetic closed Telegram state'
    return mapped, target / 'tree', journal


def main():
    if len(sys.argv) != 4 or os.geteuid() != 0:
        raise RuntimeError('requires an isolated root target zone and pin')
    private = Path('/tmp/zone-private')
    private.mkdir(mode=0o700)
    (private / 'target-only').write_text('target')
    assert not (private / 'source-only').exists()
    with tempfile.TemporaryDirectory(prefix='target-', dir=private) as name:
        root = Path(name)
        destination = root / 'incoming'
        destination.mkdir(mode=0o700)
        config = SOURCE.settings(root)
        server, socket_path = DB.start_server(root, 'target')
        try:
            receive(destination, config, sys.argv[1])
            captured = destination / f'closed-recovery-{PAIR.BOT}-{PAIR.OPERATION}'
            assert verify(captured, *COMMON, TOKEN)['verified']
            package = prepare(root, captured, config, tenant_owned=True)
            mapped, state, journal = restore(root, package, socket_path)
            reverse = module('reverse_fixture', 'test-recovery-handoff-return.py')
            reverse.run_target(root, mapped, state, journal, socket_path, config, sys.argv[2], sys.argv[3])
        finally:
            DB.stop_server(server)
    assert not (private / 'source-only').exists()
    print('T4_CLOSED_TARGET_VERIFIED', flush=True)


if __name__ == '__main__':
    main()
