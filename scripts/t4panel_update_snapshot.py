#!/usr/bin/env python3
"""Offline update-inbox snapshot candidate; it does not initiate a transfer."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat

from t4panel_scheduler_control import control_lock
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_identity import publish, read, verify
from t4panel_update_intake import lock as intake_lock, paused


def _directory(root, owner):
    root = Path(root)
    info = root.lstat()
    if (not root.is_absolute() or not stat.S_ISDIR(info.st_mode) or info.st_uid != owner
            or stat.S_IMODE(info.st_mode) != 0o700 or os.path.realpath(root) != str(root)):
        raise ValueError('unsafe update snapshot directory')
    return root


def _digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _write(path, content):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        with os.fdopen(fd, 'wb', closefd=False) as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
    finally:
        os.close(fd)


def _sync(root):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _copy(store, destination, *, max_bytes=None, check_space=None):
    if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 1):
        raise ValueError('invalid inbox snapshot size limit')
    if max_bytes is not None:
        pages = store.db.execute('PRAGMA page_count').fetchone()[0]
        page_size = store.db.execute('PRAGMA page_size').fetchone()[0]
        if pages * page_size > max_bytes:
            raise ValueError('update inbox exceeds snapshot size limit')
    path = destination / f'updates-{store.bot}.sqlite3'
    _write(path, b'')
    target = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, isolation_level=None, timeout=5)
    try:
        target.execute('PRAGMA foreign_keys = ON')
        target.execute('PRAGMA synchronous = EXTRA')
        if max_bytes is None and check_space is None:
            store.db.backup(target)
        else:
            def progress(_status, _remaining, total):
                if max_bytes is not None and total * page_size > max_bytes:
                    raise ValueError('update inbox exceeds snapshot size limit')
                if check_space is not None:
                    check_space()
            store.db.backup(target, pages=128, progress=progress)
        if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('update inbox snapshot integrity check failed')
        token = read(store.root, store.bot, store.owner)
        verify(target, token)
        counts = target.execute("SELECT COUNT(*),SUM(state='queued'),SUM(state='leased') FROM updates").fetchone()
    finally:
        target.close()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    publish(destination, store.bot, token)
    data = {'schema': 1, 'botId': store.bot, 'sha256': _digest(path),
            'total': counts[0], 'queued': counts[1] or 0, 'leased': counts[2] or 0}
    _write(destination / 'manifest.json', (json.dumps(data, separators=(',', ':')) + '\n').encode())
    _sync(destination)
    return data


def export(store, manager, destination_root, *, timeout=0):
    """Export only after a bot is stopped, drained, and its intake is paused."""
    if (store.owner != manager.root_uid or type(timeout) not in (int, float)
            or not 0 <= timeout <= 300):
        raise ValueError('invalid update snapshot request')
    root, bot = _directory(destination_root, store.owner), store.bot
    with control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        operation = manager._operation_lock(bot, blocking=False)
        try:
            state = manager.state(bot)
            if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
                raise RuntimeError('bot must be stopped before snapshot')
            with manager._wait_for_drain(bot, timeout):
                dispatch = dispatch_lock(store)
                if dispatch is None:
                    raise RuntimeError('update dispatcher is busy')
                try:
                    with intake_lock(bot, store.root, exclusive=True, owner=store.owner):
                        if not paused(bot, store.root, owner=store.owner):
                            raise RuntimeError('update intake must be paused before snapshot')
                        name = f'updates-{bot}-{secrets.token_hex(16)}'
                        staging, final = root / ('.' + name), root / name
                        staging.mkdir(mode=0o700)
                        result = _copy(store, staging)
                        os.rename(staging, final)
                        _sync(root)
                        return {'path': str(final), **result}
                finally:
                    os.close(dispatch)
        finally:
            os.close(operation)
