#!/usr/bin/env python3
"""Exercise bot-database read locks with disposable MariaDB instances."""
import importlib.util
import os
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile
import time

import t4panel_backup_read_lock as locks
import t4panel_backup_sql as backup_sql
import t4panel_backup_inventory as objects
import t4panel_backup_rows as rows

SPEC = importlib.util.spec_from_file_location('backup_fixture', Path(__file__).with_name('test-backup-mariadb.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)
VERIFY_SPEC = importlib.util.spec_from_file_location('backup_verifier', Path(__file__).with_name('verify-test-bot-backup.py'))
VERIFY = importlib.util.module_from_spec(VERIFY_SPEC)
VERIFY_SPEC.loader.exec_module(VERIFY)


def command(client, sql, timeout=10):
    result = subprocess.run(client + ['-e', sql], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError('disposable database command failed')
    return result.stdout.decode().splitlines()


def reject(action):
    try:
        action()
    except (ValueError, RuntimeError, OSError):
        return
    raise AssertionError('unsafe database read lock was accepted')


def block_one_bot(root, socket, client):
    credentials = root / 'backup.cnf'
    credentials.write_text('[client]\nuser=root\nprotocol=socket\nsocket=' + str(socket) + '\n')
    credentials.chmod(0o600)
    snapshot = root / 'snapshot.sql'
    writer = None
    try:
        with locks.read_lock('backup_a', socket) as fence:
            assert set(fence.tables) == {'items', 'odd`name'}
            assert fence.defaults == {'characterSet': 'utf8mb4', 'collation': 'utf8mb4_unicode_ci'}
            expected = fence.objects
            expected_rows = fence.rows
            assert expected_rows['tables'] == 2 and expected_rows['rows'] == 1
            assert expected['counts'] == {'baseTables': 2, 'views': 1, 'triggers': 1,
                                          'procedures': 1, 'functions': 1, 'events': 1, 'sequences': 0}
            writer = subprocess.Popen(client + ['-e', 'INSERT INTO backup_a.items VALUES (2)'],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(.3)
            assert writer.poll() is None, 'selected bot write was not blocked'
            command(client, 'INSERT INTO backup_b.items VALUES (2)')
            backup_sql.dump('backup_a', credentials, snapshot)
            fence.verify()
        assert writer.wait(timeout=10) == 0
        assert command(client, 'SELECT COUNT(*) FROM backup_a.items; SELECT COUNT(*) FROM backup_b.items') == ['2', '2']
        restored, restored_socket = FIXTURE.start_server(root, 'restored')
        try:
            target = locks.client(restored_socket)
            VERIFY.restore_sql(target, 'backup_a', fence.defaults, snapshot, 2,
                               object_inventory=expected, row_inventory=expected_rows)
            assert command(target, 'SELECT COUNT(*) FROM backup_a.items') == ['1']
            assert objects.read(target, 'backup_a') == expected
            command(target, 'DROP EVENT backup_a.fixture_event')
            assert objects.read(target, 'backup_a') != expected
            command(target, 'DROP DATABASE backup_a')
            wrong = {**expected, 'sha256': '0' * 64}
            reject(lambda: VERIFY.restore_sql(target, 'backup_a', fence.defaults, snapshot, 2,
                                              object_inventory=wrong))
            command(target, 'DROP DATABASE backup_a')
            wrong_rows = rows.summarize([('items', 0), ('odd`name', 1)])
            assert wrong_rows['rows'] == expected_rows['rows']
            reject(lambda: VERIFY.restore_sql(target, 'backup_a', fence.defaults, snapshot, 2,
                                              row_inventory=wrong_rows))
        finally:
            FIXTURE.stop_server(restored)
    finally:
        if writer is not None and writer.poll() is None:
            writer.terminate()
            writer.wait(timeout=10)


def lock_loss(socket):
    def interrupted():
        with locks.read_lock('backup_a', socket) as fence:
            fence.process.terminate()
            fence.process.wait(timeout=10)
    reject(interrupted)


def changed_defaults(socket, client):
    with locks.read_lock('backup_a', socket) as fence:
        command(client, 'ALTER DATABASE backup_a COLLATE utf8mb4_general_ci')
        try:
            reject(fence.verify)
        finally:
            command(client, 'ALTER DATABASE backup_a COLLATE utf8mb4_unicode_ci')


def changed_objects(socket, client):
    with locks.read_lock('backup_a', socket) as fence:
        command(client, 'CREATE EVENT backup_a.extra_event ON SCHEDULE EVERY 1 DAY DO SET @fixture=1')
        try:
            reject(fence.verify)
        finally:
            command(client, 'DROP EVENT backup_a.extra_event')


def versioned_table(socket):
    with locks.read_lock('versioned_db', socket):
        pass


def sequence_table(socket):
    with locks.read_lock('sequence_db', socket):
        pass


def killed_parent(socket, client):
    source = ('import sys,time; sys.path.insert(0,sys.argv[1]); '
              'from t4panel_backup_read_lock import read_lock; '
              'guard=read_lock("backup_a",sys.argv[2]); guard.__enter__(); '
              'print("ready",flush=True); time.sleep(60)')
    process = subprocess.Popen([sys.executable, '-c', source, str(Path(__file__).parent), str(socket)],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    writer = None
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            assert selector.select(10) and process.stdout.readline() == b'ready\n'
        writer = subprocess.Popen(client + ['-e', 'INSERT INTO backup_a.items VALUES (3)'],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(.3)
        assert writer.poll() is None
        process.kill()
        process.wait(timeout=10)
        assert writer.wait(timeout=10) == 0, 'orphaned database read lock did not release'
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        if writer is not None and writer.poll() is None:
            writer.terminate()
            writer.wait(timeout=10)
        process.stdout.close()


def run():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('this fixture requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-backup-lock-') as name:
        root = Path(name)
        server, socket = FIXTURE.start_server(root, 'source')
        try:
            client = locks.client(socket)
            command(client, 'CREATE DATABASE backup_a CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci; '
                    'CREATE DATABASE backup_b; CREATE DATABASE empty_db; '
                    'CREATE TABLE backup_a.items (id INT PRIMARY KEY); '
                    'CREATE TABLE backup_a.`odd``name` (id INT); CREATE TABLE backup_b.items (id INT); '
                    'INSERT INTO backup_a.items VALUES (1); INSERT INTO backup_b.items VALUES (1); '
                    'CREATE VIEW backup_a.fixture_view AS SELECT id FROM backup_a.items; '
                    'CREATE TRIGGER backup_a.fixture_trigger AFTER INSERT ON backup_a.items FOR EACH ROW SET @fixture=1; '
                    'CREATE PROCEDURE backup_a.fixture_proc() SELECT 1; '
                    'CREATE FUNCTION backup_a.fixture_func() RETURNS INT DETERMINISTIC RETURN 1; '
                    'CREATE EVENT backup_a.fixture_event ON SCHEDULE EVERY 1 DAY DO SET @fixture=1')
            block_one_bot(root, socket, client)
            with locks.read_lock('empty_db', socket) as fence:
                assert not fence.tables
            reject(lambda: locks.inventory('missing_db', socket))
            injection = "backup_a'; DROP DATABASE backup_b; -- "
            reject(lambda: locks.inventory(injection, socket))
            reject(lambda: locks.defaults(injection, socket))
            command(client, 'CREATE DATABASE versioned_db; CREATE TABLE versioned_db.history (id INT) WITH SYSTEM VERSIONING')
            reject(lambda: versioned_table(socket))
            command(client, 'CREATE DATABASE sequence_db; CREATE SEQUENCE sequence_db.fixture_sequence NOCACHE')
            reject(lambda: sequence_table(socket))
            assert command(client, 'SELECT COUNT(*) FROM backup_b.items') == ['2']
            reject(lambda: locks.socket_identity(root / 'missing.sock'))
            symlink = root / 'socket-link'
            symlink.symlink_to(socket)
            reject(lambda: locks.socket_identity(symlink))
            lock_loss(socket)
            changed_defaults(socket, client)
            changed_objects(socket, client)
            killed_parent(socket, client)
        finally:
            FIXTURE.stop_server(server)
    print('database read locks, peer availability, restore and interrupted-owner release passed')


if __name__ == '__main__':
    run()
