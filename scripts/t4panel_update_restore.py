#!/usr/bin/env python3
"""Offline inbox snapshot restore candidate; never activates bot or webhook."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
from types import SimpleNamespace

from t4panel_lifecycle import checked_bot
from t4panel_scheduler_control import control_lock
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_identity import publish, read, verify
from t4panel_update_intake import lock as intake_lock, paused
from t4panel_update_snapshot import _digest, _directory, _sync
from t4panel_webhook_config import unique_fields


def _file(path, owner, limit=None):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600 or (limit is not None and info.st_size > limit)):
        raise ValueError('unsafe update snapshot file')
    return path


def inspect(bot, snapshot, *, owner=0):
    checked_bot(bot)
    root = _directory(snapshot, owner)
    manifest_path = _file(root / 'manifest.json', owner, 4096)
    data = json.loads(manifest_path.read_bytes(), object_pairs_hook=unique_fields)
    if (not isinstance(data, dict) or set(data) != {'schema', 'botId', 'sha256', 'total', 'queued', 'leased'}
            or type(data['schema']) is not int or data['schema'] != 1 or data['botId'] != bot
            or any(type(data[field]) is not int or data[field] < 0 for field in ('total', 'queued', 'leased'))
            or data['queued'] + data['leased'] != data['total']):
        raise ValueError('invalid update snapshot manifest')
    database = _file(root / f'updates-{bot}.sqlite3', owner)
    if not isinstance(data['sha256'], str) or _digest(database) != data['sha256']:
        raise ValueError('update snapshot digest mismatch')
    token = read(root, bot, owner)
    db = sqlite3.connect(database.as_uri() + '?mode=ro&immutable=1', uri=True)
    try:
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('update snapshot integrity check failed')
        verify(db, token)
        counts = db.execute("SELECT COUNT(*),SUM(state='queued'),SUM(state='leased') FROM updates").fetchone()
        if (counts[0], counts[1] or 0, counts[2] or 0) != (data['total'], data['queued'], data['leased']):
            raise ValueError('update snapshot counts do not match')
    finally:
        db.close()
    return data, token


def _copy(bot, snapshot, destination, manifest, token, owner):
    source = _file(snapshot / f'updates-{bot}.sqlite3', owner)
    path = destination / f'updates-{bot}.sqlite3'
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        with source.open('rb') as input_file, os.fdopen(fd, 'wb', closefd=False) as output:
            shutil.copyfileobj(input_file, output, length=1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
    finally:
        os.close(fd)
    if _digest(path) != manifest['sha256']:
        raise ValueError('restored update snapshot digest mismatch')
    publish(destination, bot, token)
    _sync(destination)


def restore(bot, snapshot, destination, manager, *, timeout=0):
    """Restore only into an empty, paused and stopped bot inbox."""
    checked_bot(bot)
    if type(timeout) not in (int, float) or not 0 <= timeout <= 300:
        raise ValueError('invalid update restore timeout')
    owner = manager.root_uid
    source, target = _directory(snapshot, owner), _directory(destination, owner)
    manifest, token = inspect(bot, source, owner=owner)
    with control_lock(bot, root=manager.state_root, owner=owner):
        operation = manager._operation_lock(bot, blocking=False)
        try:
            state = manager.state(bot)
            if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
                raise RuntimeError('bot must be stopped before restore')
            with manager._wait_for_drain(bot, timeout):
                dispatch = dispatch_lock(SimpleNamespace(root=target, bot=bot, owner=owner))
                if dispatch is None:
                    raise RuntimeError('update dispatcher is busy')
                try:
                    with intake_lock(bot, target, exclusive=True, owner=owner):
                        if not paused(bot, target, owner=owner):
                            raise RuntimeError('update intake must be paused before restore')
                        if os.path.lexists(target / f'updates-{bot}.seal'):
                            raise FileExistsError('update inbox already exists')
                        _copy(bot, source, target, manifest, token, owner)
                        return {'botId': bot, 'restored': True, 'total': manifest['total']}
                finally:
                    os.close(dispatch)
        finally:
            os.close(operation)
