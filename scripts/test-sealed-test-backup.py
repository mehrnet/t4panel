#!/usr/bin/env python3
"""Exercise encrypted test-bot backup sets with disposable Git and MariaDB."""
import hashlib
import importlib.util
import json
import fcntl
import os
from pathlib import Path
import struct
import subprocess
import tempfile
from unittest.mock import patch

import t4panel_backup_bundle as bundle
import t4panel_backup_inventory as objects
import t4panel_backup_rows as rows
import t4panel_sealed_backup as sealed
import t4panel_sealed_backup_crypto as crypto
import t4panel_sealed_backup_frame as frame
import t4panel_sealed_backup_storage as storage
import t4panel_stopped_backup_set as stopped
from t4panel_update_snapshot import _copy, _write
from t4panel_update_store import UpdateStore

BOT, PEER, OPERATION = '8863203143', '8973044179', 'a' * 32
KEY = b'synthetic-backup-authentication-key' * 2


def load(name):
    spec = importlib.util.spec_from_file_location('backup_fixture', Path(__file__).with_name(name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DB = load('test-backup-mariadb.py')


def command(args, **kwargs):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)


def keys(root, name):
    identity = root / name
    command(['/usr/bin/age-keygen', '-o', str(identity)])
    identity.chmod(0o600)
    recipient = command(['/usr/bin/age-keygen', '-y', str(identity)]).stdout.decode('ascii').strip()
    return identity, recipient


def fixture(root, socket, key):
    tree, incoming = root / 'source-tree', root / 'incoming-inbox'
    tree.mkdir(mode=0o700)
    incoming.mkdir(mode=0o700)
    command(['git', 'init', '-q', str(tree)])
    (tree / 'config.php').write_text('private synthetic config\n')
    command(['git', '-C', str(tree), 'add', 'config.php'])
    command(['git', '-C', str(tree), '-c', 'user.name=Fixture', '-c',
             'user.email=fixture@example.invalid', 'commit', '-qm', 'initial'])
    head = command(['git', '-C', str(tree), 'rev-parse', 'HEAD']).stdout
    (tree / 'config.php').write_text('modified private synthetic config\n')
    (tree / 'private.txt').write_text('untracked private synthetic file\n')
    client = ['mariadb', '--no-defaults', f'--socket={socket}', '-uroot']
    DB.create_database(client)
    credentials = root / 'fixture.cnf'
    credentials.write_text(f'[client]\nuser=root\nsocket={socket}\n')
    credentials.chmod(0o600)
    target = root / 'source-set'
    target.mkdir(mode=0o700)
    bundle.create(BOT, tree, 'source_db', credentials, key, target / 'backup')
    inbox = target / 'inbox'
    inbox.mkdir(mode=0o700)
    UpdateStore.provision(BOT, incoming)
    store = UpdateStore(BOT, incoming)
    try:
        assert store.enqueue({'update_id': 123, 'message': {'text': 'synthetic private update'}})
        _copy(store, inbox)
    finally:
        store.close()
    reader = client + ['--batch', '--skip-column-names']
    inventory = objects.read(reader, 'source_db')
    row_inventory = rows.read(reader, 'source_db', rows.tables(reader, 'source_db'))
    assert inventory['counts'] == {'baseTables': 4, 'views': 1, 'triggers': 1,
                                    'procedures': 1, 'functions': 1, 'events': 1, 'sequences': 1}
    _write(target / 'set.json', stopped.make(target, BOT, OPERATION, KEY, 123456,
                                            defaults={'characterSet': 'utf8mb4', 'collation': 'utf8mb4_general_ci'},
                                            base_table_count=4, object_inventory=inventory, row_inventory=row_inventory))
    return target, head


def rejected(fn):
    try:
        fn()
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        return
    raise AssertionError('unsafe encrypted backup operation succeeded')


def fingerprint(root):
    result = {}
    for path in root.rglob('*'):
        if path.is_file():
            result[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def restore_check(root, recovered, key, target_socket, head):
    receipt = stopped.verify(recovered, BOT, OPERATION, KEY)
    assert receipt['verified'] and receipt['databaseObjects']['counts']['views'] == 1
    restored = root / 'restored'
    manifest = bundle.restore_bundle(BOT, recovered / 'backup', key, restored)
    assert manifest['database'] == 'source_db'
    tree = restored / 'tree'
    assert command(['git', '-C', str(tree), 'rev-parse', 'HEAD']).stdout == head
    command(['git', '-C', str(tree), 'fsck', '--full'])
    assert (tree / 'private.txt').read_text() == 'untracked private synthetic file\n'
    assert (tree / 'config.php').read_text() == 'modified private synthetic config\n'
    client = ['mariadb', '--no-defaults', f'--socket={target_socket}', '-uroot']
    command(client + ['-e', 'CREATE DATABASE source_db CHARACTER SET utf8mb4'])
    command(client + ['source_db'], input=(restored / 'database.sql').read_bytes())
    assert objects.read(client + ['--batch', '--skip-column-names'], 'source_db') == receipt['databaseObjects']
    reader = client + ['--batch', '--skip-column-names']
    assert rows.read(reader, 'source_db', rows.tables(reader, 'source_db')) == receipt['databaseRows']
    result = command(client + ['--batch', '--skip-column-names', 'source_db', '-e',
                              'SELECT COUNT(*) FROM items; SELECT COUNT(*) FROM item_view']).stdout
    assert result.splitlines() == [b'2', b'2']


def failures(root, source, encrypted, key, identity, other_identity, recipient):
    dest_root = root / 'failures'
    dest_root.mkdir(mode=0o700)
    dest = dest_root / (BOT + '-' + OPERATION)
    wrong_key = root / 'wrong-key'
    _write(wrong_key, b'x' * 64)
    for bot, op, auth, age in ((PEER, OPERATION, key, identity), (BOT, 'b' * 32, key, identity),
                               (BOT, OPERATION, wrong_key, identity), (BOT, OPERATION, key, other_identity)):
        out = dest_root / (bot + '-' + op)
        rejected(lambda: sealed.unseal(encrypted, out, bot, op, auth, age))
        assert not out.exists()
    for name in ('tampered', 'truncated'):
        damaged = root / name
        data = bytearray(encrypted.read_bytes())
        if name == 'tampered':
            data[len(data) // 2] ^= 1
        else:
            data = data[:-20]
        _write(damaged, data)
        rejected(lambda: sealed.unseal(damaged, dest, BOT, OPERATION, key, identity))
        assert not dest.exists()
    forged_inputs(root, source, dest, key, identity, recipient)
    identity.chmod(0o644)
    try:
        rejected(lambda: sealed.unseal(encrypted, dest, BOT, OPERATION, key, identity))
    finally:
        identity.chmod(0o600)
    rejected(lambda: sealed.seal(source, dest_root / (BOT + '-' + OPERATION + '.age'),
                                 BOT, OPERATION, key, 'age-plugin-invalid'))
    with patch.object(storage, 'RESERVE', 1 << 60):
        rejected(lambda: sealed.unseal(encrypted, dest, BOT, OPERATION, key, identity))
    assert not dest.exists()
    lock = os.open(dest_root / '.sealed-backup.lock', os.O_RDWR | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rejected(lambda: sealed.unseal(encrypted, dest, BOT, OPERATION, key, identity))
    finally:
        os.close(lock)
    link = root / 'identity-link'
    link.symlink_to(identity)
    rejected(lambda: sealed.unseal(encrypted, dest, BOT, OPERATION, key, link))
    extra = source / 'unexpected'
    _write(extra, b'x')
    try:
        rejected(lambda: sealed.seal(source, dest_root / (BOT + '-' + OPERATION + '.age'),
                                     BOT, OPERATION, key, recipient))
    finally:
        extra.unlink()
    dest.mkdir(mode=0o700)
    _write(dest / 'sentinel', b'untouched')
    rejected(lambda: sealed.unseal(encrypted, dest, BOT, OPERATION, key, identity))
    assert (dest / 'sentinel').read_bytes() == b'untouched'
    assert not list(dest_root.glob('.sealed-backup-*'))


def cli_check(root, source, key, identity, recipient):
    export, recovered = root / 'cli-export', root / 'cli-recovered'
    export.mkdir(mode=0o700)
    recovered.mkdir(mode=0o700)
    encrypted = export / (BOT + '-' + OPERATION + '.age')
    target = recovered / (BOT + '-' + OPERATION)
    script = Path(__file__).with_name('seal-test-bot-backup.py')
    output = command(['python3', str(script), 'seal', BOT, OPERATION, str(source), str(encrypted),
                      str(key), recipient]).stdout
    assert json.loads(output)['encrypted'] and b'private synthetic' not in output
    output = command(['python3', str(script), 'unseal', BOT, OPERATION, str(encrypted), str(target),
                      str(key), str(identity)]).stdout
    assert json.loads(output)['recovered'] and b'private synthetic' not in output
    assert fingerprint(target) == fingerprint(source)


def forged_inputs(root, source, dest, key, identity, recipient):
    with sealed._output(root / 'source-frame') as output:
        frame.pack(source, BOT, output)
    original = (root / 'source-frame').read_bytes()
    for name, old, new in (('receipt', BOT.encode(), PEER.encode()),
                           ('sqlite', b'SQLite format 3', b'XQLite format 3')):
        assert old in original
        forged = root / ('forged-' + name)
        _write(forged, original.replace(old, new, 1))
        ciphertext = root / ('forged-' + name + '.age')
        crypto.run(forged, ciphertext, recipient=recipient)
        with patch('t4panel_update_restore.sqlite3.connect', side_effect=AssertionError('unauthenticated SQLite')):
            rejected(lambda: sealed.unseal(ciphertext, dest, BOT, OPERATION, key, identity))
        assert not dest.exists()
    for name, content in (('large', original[:len(frame.MAGIC)] + struct.pack('!Q', 4097) + original[len(frame.MAGIC) + 8:]),
                          ('trailing', original + b'x')):
        malformed = root / ('malformed-' + name)
        _write(malformed, content)
        ciphertext = root / ('malformed-' + name + '.age')
        crypto.run(malformed, ciphertext, recipient=recipient)
        rejected(lambda: sealed.unseal(ciphertext, dest, BOT, OPERATION, key, identity))
        assert not dest.exists()


def main():
    assert os.geteuid() == 0
    with tempfile.TemporaryDirectory(prefix='t4-sealed-fixture-') as name:
        root = Path(name)
        os.chmod(root, 0o700)
        source_db, source_socket = DB.start_server(root, 'source')
        target_db = None
        try:
            target_db, target_socket = DB.start_server(root, 'target')
            key = root / 'backup-key'
            _write(key, KEY)
            identity, recipient = keys(root, 'identity')
            other_identity, _ = keys(root, 'other-identity')
            source, head = fixture(root, source_socket, key)
            before = fingerprint(source)
            encrypted_root = root / 'encrypted'
            encrypted_root.mkdir(mode=0o700)
            encrypted = encrypted_root / (BOT + '-' + OPERATION + '.age')
            assert sealed.seal(source, encrypted, BOT, OPERATION, key, recipient)['verified']
            assert b'private synthetic' not in encrypted.read_bytes() and fingerprint(source) == before
            recovered_root = root / 'recovered'
            recovered_root.mkdir(mode=0o700)
            recovered = recovered_root / (BOT + '-' + OPERATION)
            assert sealed.unseal(encrypted, recovered, BOT, OPERATION, key, identity)['verified']
            assert fingerprint(recovered) == before
            restore_check(root, recovered, key, target_socket, head)
            failures(root, source, encrypted, key, identity, other_identity, recipient)
            cli_check(root, source, key, identity, recipient)
            print('encrypted set, isolated SQL/Git recovery, tampering and identity checks passed')
        finally:
            if target_db is not None:
                DB.stop_server(target_db)
            DB.stop_server(source_db)


if __name__ == '__main__':
    main()
