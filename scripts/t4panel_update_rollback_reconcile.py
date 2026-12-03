#!/usr/bin/env python3
"""Reconcile a fenced, interrupted same-host inbox rollback without activation."""
from contextlib import ExitStack, closing
import json
import os
import stat

from t4panel_lifecycle import checked_bot
from t4panel_update_compare import fingerprint
from t4panel_update_identity import check_database
from t4panel_update_restore import _file, inspect
from t4panel_update_rollback import _fenced, _open, _verify
from t4panel_update_snapshot import _directory, _sync, _write
from t4panel_update_snapshot_auth import TRANSFER, authenticate
from t4panel_update_transfer_ledger import _lock
from t4panel_webhook_config import unique_fields


def _pending(path, expected, owner):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
            raise ValueError('unsafe rollback record')
        record = json.loads(os.read(descriptor, 4097), object_pairs_hook=unique_fields)
        if not isinstance(record, dict) or record != expected or type(record.get('schema')) is not int:
            raise ValueError('rollback record does not match authenticated snapshots')
    finally:
        os.close(descriptor)


def reconcile_rollback(bot, source, target, source_manager, target_manager, original, latest,
                       origin_id, origin_tag, rollback_id, rollback_tag, key, ledger):
    """Record an abort or completion only when both stopped inboxes prove the outcome."""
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
    lock = _lock(ledger, bot, owner)
    try:
        stem = f'{bot}-{rollback_id}'
        complete = ledger / (stem + '.rollback-complete')
        if os.path.lexists(complete):
            raise FileExistsError('rollback is already reconciled')
        with ExitStack() as stack:
            for root, manager in sorted(((source, source_manager), (target, target_manager)), key=lambda item: str(item[0])):
                stack.enter_context(_fenced(bot, root, manager))
            authenticate(bot, original, origin_id, key, origin_tag, owner=owner)
            authenticate(bot, latest, rollback_id, key, rollback_tag, owner=owner)
            first, _ = inspect(bot, original, owner=owner)
            last, _ = inspect(bot, latest, owner=owner)
            expected = {'schema': 1, 'botId': bot, 'originId': origin_id, 'rollbackId': rollback_id,
                        'originSha256': first['sha256'], 'targetSha256': last['sha256']}
            _pending(ledger / (stem + '.rollback-pending'), expected, owner)
            try:
                _verify(bot, source, target, original, latest, owner)
                outcome = 'aborted'
            except ValueError:
                _verify(bot, source, target, original, latest, owner, source_snapshot='latest')
                backup = _file(source / f'rollback-{bot}-{rollback_id}.before.sqlite3', owner)
                with closing(_open(backup, immutable=True)) as old, closing(_open(original / f'updates-{bot}.sqlite3', immutable=True)) as saved:
                    if fingerprint(old) != fingerprint(saved):
                        raise ValueError('rollback recovery copy does not match the original')
                check_database(backup, owner)
                outcome = 'completed'
            check_database(source / f'updates-{bot}.sqlite3', owner)
            _write(complete, (outcome + '\n').encode())
            _sync(ledger)
            return {'botId': bot, 'rollbackId': rollback_id, 'outcome': outcome}
    finally:
        os.close(lock)
