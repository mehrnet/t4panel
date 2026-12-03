#!/usr/bin/env python3
"""Offline same-host inbox rollback rehearsal; no zone activation or network transfer."""
from contextlib import ExitStack, closing, contextmanager
import json
import os
from pathlib import Path
import shutil
import sqlite3
from types import SimpleNamespace

from t4panel_lifecycle import checked_bot
from t4panel_scheduler_control import control_lock
from t4panel_update_compare import fingerprint, preserves
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_identity import database_lock, read, verify
from t4panel_update_intake import lock as intake_lock, paused
from t4panel_update_restore import _file, inspect
from t4panel_update_snapshot import _digest, _directory, _sync, _write
from t4panel_update_snapshot_auth import TRANSFER, authenticate
from t4panel_update_transfer_ledger import _lock as ledger_lock, unresolved


@contextmanager
def _fenced(bot, root, manager):
    owner = manager.root_uid
    with control_lock(bot, root=manager.state_root, owner=owner):
        operation = manager._operation_lock(bot, blocking=False)
        try:
            state = manager.state(bot)
            if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
                raise RuntimeError('both bots must be stopped before rollback')
            with manager._wait_for_drain(bot, 0):
                dispatch = dispatch_lock(SimpleNamespace(bot=bot, root=root, owner=owner))
                if dispatch is None:
                    raise RuntimeError('update dispatcher is busy')
                try:
                    with intake_lock(bot, root, exclusive=True, owner=owner):
                        if not paused(bot, root, owner=owner):
                            raise RuntimeError('both update intakes must be paused')
                        guard = database_lock(root, bot, owner, exclusive=True)
                        try:
                            yield
                        finally:
                            os.close(guard)
                finally:
                    os.close(dispatch)
        finally:
            os.close(operation)


def _open(path, *, immutable):
    mode = '?mode=ro&immutable=1' if immutable else '?mode=rw'
    database = sqlite3.connect(path.as_uri() + mode, uri=True, isolation_level=None, timeout=5)
    if database.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
        database.close()
        raise ValueError('inbox integrity check failed')
    return database


def _verify(bot, source, target, original, latest, owner, *, source_snapshot='original'):
    manifest, token = inspect(bot, original, owner=owner)
    current_manifest, current_token = inspect(bot, latest, owner=owner)
    if token != current_token or read(source, bot, owner) != token or read(target, bot, owner) != token:
        raise ValueError('rollback inbox identities differ')
    paths = [source / f'updates-{bot}.sqlite3', target / f'updates-{bot}.sqlite3',
             original / f'updates-{bot}.sqlite3', latest / f'updates-{bot}.sqlite3']
    for path in paths:
        _file(path, owner)
    with ExitStack() as stack:
        databases = [stack.enter_context(closing(_open(path, immutable=index >= 2)))
                     for index, path in enumerate(paths)]
        for db in databases:
            verify(db, token)
        src, dst, first, last = databases
        expected = first if source_snapshot == 'original' else last
        if fingerprint(src) != fingerprint(expected) or fingerprint(dst) != fingerprint(last):
            raise ValueError('a zone inbox changed since its snapshot')
        if not preserves(first, last):
            raise ValueError('rollback snapshot does not preserve original updates')
    for path in paths[:2]:
        if any(os.path.lexists(str(path) + suffix) for suffix in ('-journal', '-wal', '-shm')):
            raise RuntimeError('inbox has unresolved SQLite sidecars')
    return manifest, current_manifest


def _copy(source, destination, expected):
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        with source.open('rb') as input_file, os.fdopen(descriptor, 'wb', closefd=False) as output:
            shutil.copyfileobj(input_file, output, length=1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
    finally:
        os.close(descriptor)
    if _digest(destination) != expected:
        raise ValueError('rollback inbox copy changed')


def rollback_local(bot, source, target, source_manager, target_manager, original, latest,
                   origin_id, origin_tag, rollback_id, rollback_tag, key, ledger):
    """Restore target state to source only while both local zones remain fenced."""
    checked_bot(bot)
    if any(not isinstance(value, str) or not TRANSFER.fullmatch(value) for value in (origin_id, rollback_id)):
        raise ValueError('invalid rollback transfer ID')
    owner = source_manager.root_uid
    if target_manager.root_uid != owner:
        raise ValueError('zone owners differ')
    source, target, original, latest, ledger = (_directory(path, owner) for path in
                                                 (source, target, original, latest, ledger))
    if source == target or source_manager.state_root == target_manager.state_root:
        raise ValueError('rollback zones must be distinct')
    authenticate(bot, original, origin_id, key, origin_tag, owner=owner)
    authenticate(bot, latest, rollback_id, key, rollback_tag, owner=owner)
    lock = ledger_lock(ledger, bot, owner)
    try:
        if unresolved(ledger, bot, owner):
            raise RuntimeError('another update transfer needs reconciliation')
        stem = f'{bot}-{rollback_id}'
        pending, complete = ledger / (stem + '.rollback-pending'), ledger / (stem + '.rollback-complete')
        if os.path.lexists(pending) or os.path.lexists(complete):
            raise FileExistsError('rollback ID was already used or needs reconciliation')
        zones = sorted(((source, source_manager), (target, target_manager)), key=lambda item: str(item[0]))
        with ExitStack() as stack:
            for root, manager in zones:
                stack.enter_context(_fenced(bot, root, manager))
            authenticate(bot, original, origin_id, key, origin_tag, owner=owner)
            authenticate(bot, latest, rollback_id, key, rollback_tag, owner=owner)
            first, last = _verify(bot, source, target, original, latest, owner)
            document = {'schema': 1, 'botId': bot, 'originId': origin_id, 'rollbackId': rollback_id,
                        'originSha256': first['sha256'], 'targetSha256': last['sha256']}
            _write(pending, (json.dumps(document, separators=(',', ':')) + '\n').encode())
            _sync(ledger)
            database = source / f'updates-{bot}.sqlite3'
            previous = source / f'rollback-{bot}-{rollback_id}.before.sqlite3'
            staged = source / f'rollback-{bot}-{rollback_id}.next.sqlite3'
            _copy(database, previous, _digest(database))
            # The recovery copy must survive a crash before the replacement is visible.
            _sync(source)
            _copy(latest / f'updates-{bot}.sqlite3', staged, last['sha256'])
            _sync(source)
            os.replace(staged, database)
            _sync(source)
            _write(complete, b'completed\n')
            _sync(ledger)
            return {'botId': bot, 'rollbackId': rollback_id, 'rolledBack': True, 'backup': str(previous)}
    finally:
        os.close(lock)
