#!/usr/bin/env python3
"""Verify SQL backup input is bounded and cannot follow a swapped symlink."""
import ctypes
import hashlib
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

import t4panel_backup_build as build
import t4panel_backup_manifest as spec

BOT = '8863203143'


def rejected(callback):
    try:
        callback()
    except (ValueError, OSError):
        return
    raise AssertionError('unsafe SQL snapshot was accepted')


def watcher_for(path):
    libc = ctypes.CDLL(None, use_errno=True)
    libc.inotify_init1.argtypes = (ctypes.c_int,)
    libc.inotify_add_watch.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32)
    watcher = libc.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
    if watcher < 0:
        raise OSError(ctypes.get_errno(), 'cannot watch synthetic secret')
    if libc.inotify_add_watch(watcher, os.fsencode(path), 0x20) < 0:
        code = ctypes.get_errno()
        os.close(watcher)
        raise OSError(code, 'cannot watch synthetic secret')
    return watcher


def check_symlink_swap(tree, sql, root):
    secret = root / 'unrelated-secret.sql'
    secret.write_text('private fixture')
    saved = root / 'original-snapshot.sql'
    destination = root / 'sql-symlink-race.tar.gz'
    watcher = watcher_for(secret)
    original = build.tree_entries

    def replace_after_scan(path):
        result = original(path)
        sql.rename(saved)
        sql.symlink_to(secret)
        return result

    try:
        with patch.object(build, 'tree_entries', side_effect=replace_after_scan):
            rejected(lambda: build.build(BOT, tree, sql, destination))
        try:
            events = os.read(watcher, 4096)
        except BlockingIOError:
            events = b''
        assert not events, 'SQL symlink swap opened an unrelated file'
        assert not destination.exists() and not list(root.glob('.t4panel-backup-*'))
    finally:
        os.close(watcher)
        if sql.is_symlink():
            sql.unlink()
        if saved.exists():
            saved.rename(sql)


class ChangedReader:
    def __init__(self, source, path, *, change):
        self.source, self.path, self.change, self.changed = source, path, change, False

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.source.close()

    def fileno(self):
        return self.source.fileno()

    def read(self, _size):
        data = os.read(self.source.fileno(), 2)
        if not self.changed:
            self.changed = True
            with self.path.open('ab' if self.change == 'grow' else 'r+b') as output:
                if self.change == 'grow':
                    output.write(b'extra')
                elif self.change == 'shrink':
                    output.truncate(2)
                else:
                    output.write(b'ZZ')
        return data


def check_changed_sql(sql):
    original = os.fdopen
    for change in ('grow', 'shrink', 'rewrite'):
        sql.write_bytes(b'12345678')
        def changed(descriptor, mode):
            return ChangedReader(original(descriptor, mode), sql, change=change)
        with patch.object(spec.os, 'fdopen', side_effect=changed):
            rejected(lambda: spec.digest(sql))


def check_special_inputs(sql, root):
    sql.write_bytes(b'12345678')
    assert spec.digest(sql) == hashlib.sha256(b'12345678').hexdigest()
    linked = root / 'hardlink.sql'
    os.link(sql, linked)
    try:
        rejected(lambda: spec.digest(sql))
    finally:
        linked.unlink()
    fifo = root / 'fifo.sql'
    os.mkfifo(fifo)
    rejected(lambda: spec.digest(fifo))


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-backup-sql-') as name:
        root = Path(name)
        tree = root / 'tree'
        tree.mkdir()
        (tree / 'file').write_text('fixture')
        sql = root / 'snapshot.sql'
        sql.write_text('SELECT 1;\n')
        check_symlink_swap(tree, sql, root)
        check_changed_sql(sql)
        check_special_inputs(sql, root)
    print('SQL symlink swaps, hard links, special files and concurrent changes rejected')


if __name__ == '__main__':
    run()
