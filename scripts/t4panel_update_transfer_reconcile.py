#!/usr/bin/env python3
"""Reconcile an interrupted offline inbox transfer without activating it."""
import json
import os
import stat
from types import SimpleNamespace

from t4panel_lifecycle import checked_bot
from t4panel_scheduler_control import control_lock
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_identity import read
from t4panel_update_intake import lock as intake_lock, paused
from t4panel_update_restore import _file, inspect
from t4panel_update_snapshot import _digest, _directory, _sync, _write
from t4panel_update_snapshot_auth import TRANSFER, authenticate
from t4panel_update_store import UpdateStore
from t4panel_update_transfer_ledger import _lock
from t4panel_webhook_config import unique_fields


def _record(path, bot, transfer_id, tag, owner):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
        raise ValueError('unsafe update transfer record')
    document = json.loads(path.read_bytes(), object_pairs_hook=unique_fields)
    if (not isinstance(document, dict) or type(document.get('schema')) is not int
            or document != {'schema': 1, 'botId': bot, 'transferId': transfer_id, 'tag': tag}):
        raise ValueError('update transfer record does not match')


def _match(bot, target, manifest, token, owner):
    path = _file(target / f'updates-{bot}.sqlite3', owner)
    if _digest(path) != manifest['sha256'] or read(target, bot, owner) != token:
        raise ValueError('restored update inbox differs from the snapshot')
    store = UpdateStore(bot, target, owner=owner)
    try:
        counts = store.stats()
        if counts != {'total': manifest['total'], 'queued': manifest['queued'], 'leased': manifest['leased']}:
            raise ValueError('restored update inbox counts differ')
    finally:
        store.close()


def reconcile(bot, snapshot, destination, manager, transfer_id, key, tag, ledger_root, *, timeout=0):
    """Mark a pending transfer complete only if the fenced target exactly matches."""
    checked_bot(bot)
    if (not isinstance(transfer_id, str) or not TRANSFER.fullmatch(transfer_id)
            or type(timeout) not in (int, float) or not 0 <= timeout <= 300):
        raise ValueError('invalid update transfer reconciliation')
    owner = manager.root_uid
    source, target, ledger = (_directory(path, owner) for path in (snapshot, destination, ledger_root))
    authenticate(bot, source, transfer_id, key, tag, owner=owner)
    manifest, token = inspect(bot, source, owner=owner)
    lock = _lock(ledger, bot, owner)
    try:
        stem = f'{bot}-{transfer_id}'
        _record(ledger / (stem + '.pending'), bot, transfer_id, tag, owner)
        if os.path.lexists(ledger / (stem + '.complete')):
            raise FileExistsError('update transfer is already complete')
        with control_lock(bot, root=manager.state_root, owner=owner):
            operation = manager._operation_lock(bot, blocking=False)
            try:
                state = manager.state(bot)
                if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
                    raise RuntimeError('bot must be stopped before reconciliation')
                with manager._wait_for_drain(bot, timeout):
                    dispatch = dispatch_lock(SimpleNamespace(root=target, bot=bot, owner=owner))
                    if dispatch is None:
                        raise RuntimeError('update dispatcher is busy')
                    try:
                        with intake_lock(bot, target, exclusive=True, owner=owner):
                            if not paused(bot, target, owner=owner):
                                raise RuntimeError('update intake must be paused before reconciliation')
                            _match(bot, target, manifest, token, owner)
                            _write(ledger / (stem + '.complete'), b'completed\n')
                            _sync(ledger)
                    finally:
                        os.close(dispatch)
            finally:
                os.close(operation)
        return {'botId': bot, 'transferId': transfer_id, 'reconciled': True}
    finally:
        os.close(lock)
