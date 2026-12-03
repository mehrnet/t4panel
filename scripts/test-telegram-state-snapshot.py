#!/usr/bin/env python3
"""Exercise offline protected local Bot API state snapshots with synthetic data."""
import os
import io
from pathlib import Path
import shutil
import tarfile
import tempfile
from unittest.mock import patch

import t4panel_telegram_state_snapshot as snapshot

BOT = '8863203143'
TOKEN = BOT + ':' + 'A' * 24
KEY = b'k' * 32


def rejects(callback, error):
    try:
        callback()
    except error as failure:
        assert TOKEN not in str(failure)
        return
    raise AssertionError('unsafe Telegram state snapshot was accepted')


def run():
    with patch.object(snapshot, 'MAX_ARCHIVE', 4):
        bounded = snapshot.BoundedArchive(io.BytesIO(b'12345'))
        assert bounded.read(4) == b'1234'
        rejects(lambda: bounded.read(4), ValueError)
    with tempfile.TemporaryDirectory(prefix='t4panel-telegram-state-') as name:
        root = Path(name)
        source, archives, restored, tampered, uncertain = (root / part for part in
            ('source', 'archives', 'restored', 'tampered', 'uncertain'))
        for directory in (source, archives, restored, tampered, uncertain):
            directory.mkdir(mode=0o700)
        tree = source / TOKEN
        tree.mkdir(mode=0o750)
        (tree / 'td.binlog').write_bytes(b'synthetic bot API state\0')
        (tree / 'td.binlog').chmod(0o600)
        (tree / 'database').mkdir(mode=0o700)
        (tree / 'database' / 'state').write_bytes(b'local database')
        operation = 'a' * 32
        options = {'service_uid': os.geteuid(), 'service_gid': os.getegid(), 'owner': os.geteuid()}
        result = snapshot.capture(BOT, TOKEN, operation, KEY, source, archives, **options)
        archive = archives / f'telegram-state-{BOT}-{operation}.tar.gz'
        assert result['botId'] == BOT and result['files'] == 3 and TOKEN not in str(result)
        with tarfile.open(archive, 'r:gz') as content:
            assert all(TOKEN not in member.name for member in content.getmembers())
        destination = restored / f'telegram-state-{BOT}-{operation}'
        rejects(lambda: snapshot.restore_staged(BOT, TOKEN, operation, KEY, result['tag'],
                                                 root / TOKEN / archive.name, destination,
                                                 owner=os.geteuid()), ValueError)
        uid = os.geteuid() or 65534
        gid = os.getegid() or 65534
        rejects(lambda: snapshot.restore_staged(BOT, TOKEN, operation, KEY, result['tag'], archive, destination,
                                                 owner=os.geteuid(), service_uid=uid), ValueError)
        rejects(lambda: snapshot.restore_staged(BOT, TOKEN, operation, KEY, result['tag'], archive, destination,
                                                 owner=os.geteuid(), service_uid=0, service_gid=gid), ValueError)
        assert not destination.exists()
        assert snapshot.restore_staged(BOT, TOKEN, operation, KEY, result['tag'], archive, destination,
                                       owner=os.geteuid(), service_uid=uid, service_gid=gid)['servicePrepared']
        assert (destination / 'tree' / 'td.binlog').read_bytes() == b'synthetic bot API state\0'
        assert (destination / 'tree' / 'database' / 'state').read_bytes() == b'local database'
        assert (destination / 'tree').stat().st_uid == uid and (destination / 'tree').stat().st_gid == gid
        assert (destination / 'tree' / 'td.binlog').stat().st_uid == uid
        assert (destination / 'tree').stat().st_mode & 0o777 == 0o700
        assert (destination / 'database.sql').read_bytes() == b''
        original_sync = snapshot.restore.sync_directory
        def interrupted_sync(path):
            if path == uncertain:
                raise OSError('injected sync failure')
            return original_sync(path)
        uncertain_destination = uncertain / f'telegram-state-{BOT}-{operation}'
        with patch.object(snapshot.restore, 'sync_directory', side_effect=interrupted_sync):
            rejects(lambda: snapshot.restore_staged(BOT, TOKEN, operation, KEY, result['tag'], archive,
                                                     uncertain_destination, owner=os.geteuid()), OSError)
        assert uncertain_destination.is_dir()
        rejects(lambda: snapshot.restore_staged(BOT, TOKEN, operation, KEY, result['tag'], archive,
                                                 uncertain_destination, owner=os.geteuid()), FileExistsError)
        rejects(lambda: snapshot.capture(BOT, TOKEN, operation, KEY, source, archives, **options), ValueError)
        rejects(lambda: snapshot.capture('8973044179', TOKEN, 'b' * 32, KEY, source, archives, **options), ValueError)
        rejects(lambda: snapshot.capture(BOT, TOKEN, 'b' * 32, KEY, root / 'missing', archives, **options), ValueError)
        tree.chmod(0o777)
        rejects(lambda: snapshot.capture(BOT, TOKEN, 'b' * 32, KEY, source, archives, **options), ValueError)
        tree.chmod(0o750)
        (tree / 'link').symlink_to('td.binlog')
        rejects(lambda: snapshot.capture(BOT, TOKEN, 'b' * 32, KEY, source, archives, **options), ValueError)
        (tree / 'link').unlink()
        (tree / ('A' * 24)).write_bytes(b'credential in filename')
        rejects(lambda: snapshot.capture(BOT, TOKEN, 'b' * 32, KEY, source, archives, **options), ValueError)
        (tree / ('A' * 24)).unlink()
        os.link(tree / 'td.binlog', tree / 'duplicate')
        rejects(lambda: snapshot.capture(BOT, TOKEN, 'b' * 32, KEY, source, archives, **options), ValueError)
        (tree / 'duplicate').unlink()
        with patch.object(snapshot, 'MAX_BYTES', 1):
            rejects(lambda: snapshot.capture(BOT, TOKEN, 'b' * 32, KEY, source, archives, **options), ValueError)
        copied = tampered / archive.name
        shutil.copyfile(archive, copied)
        copied.chmod(0o600)
        rejects(lambda: snapshot.restore_staged(BOT, BOT + ':' + 'B' * 24, operation, KEY, result['tag'], copied,
                                                 tampered / f'telegram-state-{BOT}-{operation}',
                                                 owner=os.geteuid()), ValueError)
        with copied.open('ab') as output:
            output.write(b'tampered')
        rejects(lambda: snapshot.restore_staged(BOT, TOKEN, operation, KEY, result['tag'], copied,
                                                 tampered / f'telegram-state-{BOT}-{operation}',
                                                 owner=os.geteuid()), ValueError)
        assert not (tampered / f'telegram-state-{BOT}-{operation}').exists()
        original_build = snapshot.build.build
        def mutate(*args, **kwargs):
            manifest = original_build(*args, **kwargs)
            (tree / 'td.binlog').write_bytes(b'changed')
            return manifest
        with patch.object(snapshot.build, 'build', side_effect=mutate):
            rejects(lambda: snapshot.capture(BOT, TOKEN, 'c' * 32, KEY, source, archives, **options), ValueError)
        assert not (archives / f'telegram-state-{BOT}-{"c" * 32}.tar.gz').exists()
    print('protected offline Telegram state capture and staged recovery passed')


if __name__ == '__main__':
    run()
