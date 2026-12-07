#!/usr/bin/env python3
"""Reject real mount crossings in disposable GitHub Actions fixtures."""
import os
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

import t4panel_backup_build as build
import t4panel_backup_paths as paths
import t4panel_backup_restore as restore

BOT = '8863203143'


def command(*args):
    subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def rejected(callback, destination):
    try:
        callback()
    except (ValueError, OSError):
        pass
    else:
        raise AssertionError('snapshot accepted a mount crossing')
    assert not destination.exists() and not destination.is_symlink()


def mounted(source, target, callback):
    command('mount', '--bind', str(source), str(target))
    try:
        callback()
    finally:
        command('umount', str(target))


def check_directory(tree, peer, sql, root):
    outside = peer / 'outside'
    outside.mkdir()
    (outside / 'secret').write_text('peer fixture')
    target = tree / 'mounted-directory'
    target.mkdir()
    destination = root / 'directory.tar.gz'
    mounted(outside, target, lambda: rejected(lambda: build.build(BOT, tree, sql, destination), destination))
    assert not list(root.glob('.t4panel-backup-*'))


def check_file(tree, peer, sql, root):
    outside = peer / 'secret'
    outside.write_text('peer fixture')
    target = tree / 'mounted-file'
    target.write_text('own file')
    destination = root / 'file.tar.gz'
    mounted(outside, target, lambda: rejected(lambda: build.build(BOT, tree, sql, destination), destination))
    assert not list(root.glob('.t4panel-backup-*'))


def check_race(tree, peer, sql, root):
    outside = peer / 'race'
    outside.mkdir()
    (outside / 'secret').write_text('peer fixture')
    target = tree / 'race'
    target.mkdir()
    destination = root / 'race.tar.gz'
    original = build.add_worktree

    def mount_after_scan(archive, path, entries):
        mounted(outside, target, lambda: original(archive, path, entries))

    with patch.object(build, 'add_worktree', side_effect=mount_after_scan):
        rejected(lambda: build.build(BOT, tree, sql, destination), destination)
    assert not list(root.glob('.t4panel-backup-*'))


def check_fail_closed(tree, sql, root):
    destination = root / 'unknown-mount.tar.gz'
    with patch.object(paths, 'mount_id', side_effect=ValueError('mount identity unavailable')):
        rejected(lambda: build.build(BOT, tree, sql, destination), destination)
    assert not list(root.glob('.t4panel-backup-*'))


def verify():
    with tempfile.TemporaryDirectory(prefix='t4panel-backup-mount-test-') as name:
        root = Path(name)
        tree, peer = root / 'tree', root / 'peer'
        tree.mkdir()
        peer.mkdir()
        (tree / 'ordinary').write_text('my fixture')
        (tree / 'link').symlink_to('ordinary')
        sql = root / 'database.sql'
        sql.write_text('SELECT 1;\n')
        check_directory(tree, peer, sql, root)
        check_file(tree, peer, sql, root)
        check_race(tree, peer, sql, root)
        check_fail_closed(tree, sql, root)
        archive = root / 'valid.tar.gz'
        build.build(BOT, tree, sql, archive)
        restore.restore(archive, root / 'restored', BOT)
        assert (root / 'restored/tree/ordinary').read_text() == 'my fixture'
        assert (root / 'restored/tree/link').readlink() == Path('ordinary')
    print('same-device bind-mounted files, directories, race and missing mount identity were rejected')


if __name__ == '__main__':
    if os.geteuid() != 0 or os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('requires root on a disposable GitHub Actions runner')
    verify()
