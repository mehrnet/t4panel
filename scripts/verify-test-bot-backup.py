#!/usr/bin/env python3
"""Restore an authenticated test-bot backup into a disposable local database."""
import argparse
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import t4panel_backup_auth as auth
import t4panel_backup_bundle as backup
import t4panel_backup_capacity as capacity
import t4panel_backup_manifest as spec
import t4panel_backup_inventory as objects
import t4panel_backup_rows as rows
import t4panel_backup_sql as sql_helper
import t4panel_stopped_backup_set as backup_set
from t4panel_lifecycle import checked_bot
from t4panel_telegram_install_paths import private_root
from t4panel_update_restore import inspect as inspect_inbox


def command(args, *, source=None, timeout=120, check_space=None, scratch=None):
    with tempfile.TemporaryFile(dir=scratch) as output:
        def check():
            if check_space is not None:
                check_space()
            if os.fstat(output.fileno()).st_size > 1024 * 1024:
                raise RuntimeError('isolated restore command output exceeded its limit')

        process = subprocess.Popen(args, stdin=source or subprocess.DEVNULL, stdout=output,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
        if sql_helper.wait_for_dump(process, timeout, check):
            raise RuntimeError('isolated restore command failed')
        check()
        output.seek(0)
        return output.read()


@contextmanager
def scratch_database(root, check_space=None):
    data, socket = root / 'mysql-data', root / 'mysql.sock'
    command(['/usr/bin/mariadb-install-db', '--no-defaults', '--user=root', f'--datadir={data}',
             '--auth-root-authentication-method=normal', '--skip-test-db'],
            check_space=check_space, scratch=root)
    process = subprocess.Popen(['/usr/sbin/mariadbd', '--no-defaults', '--user=root', f'--datadir={data}',
        f'--socket={socket}', f'--pid-file={root / "mysql.pid"}', f'--log-error={root / "mysql.log"}',
        '--skip-networking', '--event-scheduler=OFF', '--innodb-buffer-pool-size=32M', '--max-connections=10'],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    client = ['/usr/bin/mariadb', '--no-defaults', '--protocol=socket', f'--socket={socket}',
              '--user=root', '--batch', '--skip-column-names']
    try:
        for _ in range(200):
            if check_space is not None:
                check_space()
            if process.poll() is not None:
                raise RuntimeError('isolated database did not start')
            check = subprocess.run(client + ['-e', 'SELECT 1'], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=3, check=False)
            if check.returncode == 0:
                break
            time.sleep(.1)
        else:
            raise TimeoutError('isolated database did not become ready')
        yield client
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


def restore_sql(client, database, defaults, sql, expected_count, *, object_inventory=None, row_inventory=None,
                check_space=None, scratch=None):
    charset, collation = defaults['characterSet'], defaults['collation']
    if not spec.DATABASE.fullmatch(database):
        raise ValueError('invalid restored database identity')
    command(client + ['-e', f'CREATE DATABASE `{database}` CHARACTER SET {charset} COLLATE {collation}'],
            check_space=check_space, scratch=scratch)
    with sql.open('rb') as source:
        command(client + [database], source=source, timeout=300, check_space=check_space, scratch=scratch)
    query = ("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='" + database +
             "' AND TABLE_TYPE='BASE TABLE'; SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME "
             "FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='" + database + "'")
    lines = command(client + ['-e', query], check_space=check_space, scratch=scratch).decode('ascii').splitlines()
    if lines != [str(expected_count), charset + '\t' + collation]:
        raise RuntimeError('restored database metadata does not match the backup')
    if object_inventory is not None:
        objects.validate(object_inventory, expected_count)
        if objects.read(client, database) != object_inventory:
            raise RuntimeError('restored database object inventory does not match the backup')
    if row_inventory is not None:
        rows.validate(row_inventory, expected_count)
        if rows.read(client, database, rows.tables(client, database)) != row_inventory:
            raise RuntimeError('restored database row inventory does not match the backup')


def check_git(tree, *, check_space=None, scratch=None):
    if not (tree / '.git').is_dir():
        return False
    git = ['/usr/bin/git', '-c', f'safe.directory={tree}', '-C', str(tree)]
    command(git + ['rev-parse', '--verify', 'HEAD'], check_space=check_space, scratch=scratch)
    command(git + ['fsck', '--full'], timeout=120, check_space=check_space, scratch=scratch)
    return True


def verify(bot, operation, source, key_path, scratch_root, *, key_bytes=None):
    checked_bot(bot)
    if os.geteuid() != 0:
        raise PermissionError('isolated test restore requires root')
    source, parent = private_root(Path(source), 0), private_root(Path(scratch_root), 0)
    if (source.name != bot + '-' + operation or source == parent or source in parent.parents
            or parent in source.parents):
        raise ValueError('unsafe isolated restore paths')
    key = auth.read_key(key_path) if key_bytes is None else auth.checked_key(key_bytes)
    result = backup_set.verify(source, bot, operation, key)
    if not result['databaseDefaultsCaptured']:
        raise ValueError('backup lacks authenticated database defaults')
    inbox, _token = inspect_inbox(bot, source / 'inbox')
    with capacity.slot(parent) as space:
        with tempfile.TemporaryDirectory(prefix='t4panel-restore-', dir=parent) as name:
            scratch = Path(name)
            restored = scratch / 'restored'
            manifest = backup.restore_bundle(bot, source / 'backup', key_path, restored,
                                             check_space=space.verify, key_bytes=key)
            git = check_git(restored / 'tree', check_space=space.verify, scratch=scratch)
            with scratch_database(scratch, space.verify) as client:
                restore_sql(client, manifest['database'], result['databaseDefaults'],
                            restored / 'database.sql', result['baseTableCount'],
                            object_inventory=result.get('databaseObjects'),
                            row_inventory=result.get('databaseRows'),
                            check_space=space.verify, scratch=scratch)
            backup_set.verify(source, bot, operation, key)
            space.verify()
    report = {'botId': bot, 'verified': True, 'baseTableCount': result['baseTableCount'],
            'databaseDefaults': result['databaseDefaults'], 'gitIntegrityVerified': git,
            'inboxTotal': inbox['total'], 'inboxQueued': inbox['queued'], 'inboxLeased': inbox['leased'],
            'telegramStateIncluded': False, 'safeToActivate': False}
    if result.get('writeJournalIncluded') is True:
        report['writeJournalIncluded'] = True
    if result.get('sessionStateIncluded') is True:
        report['sessionStateIncluded'] = True
    if 'databaseObjects' in result:
        report['databaseObjectsVerified'] = True
        report['databaseRowsVerified'] = True
    return report


def container_hint():
    """Reject ordinary host use; this is a sanity check, not sandbox attestation."""
    try:
        status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
        root_mount = next(line.split() for line in Path('/proc/self/mountinfo').read_text().splitlines()
                          if line.split()[4] == '/')
        return (Path('/.dockerenv').exists() and int(status['CapEff'].strip(), 16) == 0
                and status['NoNewPrivs'].strip() == '1' and 'ro' in root_mount[5].split(',')
                and {item.name for item in Path('/sys/class/net').iterdir()} == {'lo'})
    except (OSError, KeyError, ValueError, StopIteration):
        return False


def protect_process():
    """Prevent other unprivileged container processes from reading key memory."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(4, 0, 0, 0, 0) != 0 or libc.prctl(3, 0, 0, 0, 0) != 0:
        raise RuntimeError('cannot protect verifier process memory')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bot_id')
    parser.add_argument('operation')
    parser.add_argument('--backup', required=True, type=Path)
    key = parser.add_mutually_exclusive_group(required=True)
    key.add_argument('--key-file', type=Path)
    key.add_argument('--key-stdin', action='store_true')
    parser.add_argument('--scratch-root', required=True, type=Path)
    parser.add_argument('--unsafe-host', action='store_true',
                        help='allow execution outside the contained verifier on disposable infrastructure')
    args = parser.parse_args()
    try:
        if not args.unsafe_host and not container_hint():
            raise RuntimeError('use the contained verifier; host execution requires --unsafe-host')
        key_bytes = auth.checked_key(sys.stdin.buffer.read(4097)) if args.key_stdin else None
        if key_bytes is not None:
            protect_process()
        result = verify(args.bot_id, args.operation, args.backup, args.key_file, args.scratch_root,
                        key_bytes=key_bytes)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception as error:
        print('isolated test restore failed: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
