#!/usr/bin/env python3
"""Import an offline legacy inbox while the target remains migration-fenced."""
import os

from t4panel_legacy_inbox_apply import apply
from t4panel_legacy_inbox_auth import _validate, verify_snapshot
from t4panel_migration_attestation import _read_fence
from t4panel_scheduler_control import control_lock
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import lock as intake_lock, paused
import t4panel_telegram_close_journal as close_journal
import t4panel_webhook_journal as webhook_journal


def import_fenced(store, manager, operation, epoch, key, tag, snapshot_root):
    """Import only into a stopped target; source completeness must be proven separately.

    Pending legacy updates may already have executed and are imported as
    uncertain. Completed IDs without payloads reject future duplicates rather
    than silently acknowledging them. Neither case authorizes activation.
    """
    bot, owner = store.bot, manager.root_uid
    if os.geteuid() != 0 or owner != 0 or store.owner != owner:
        raise ValueError('invalid legacy inbox import owner')
    _validate(bot, operation, epoch, key)
    with control_lock(bot, root=manager.state_root, owner=owner):
        operation_lock = manager._operation_lock(bot, blocking=False)
        try:
            state = manager.state(bot)
            if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
                raise RuntimeError('target must remain stopped before legacy inbox import')
            with manager._wait_for_drain(bot, 0), intake_lock(bot, store.root, exclusive=True, owner=owner):
                if not paused(bot, store.root, owner=owner):
                    raise RuntimeError('target update intake must remain paused')
                dispatch = dispatch_lock(store)
                if dispatch is None:
                    raise RuntimeError('target update dispatcher is busy')
                try:
                    _read_fence(manager, bot, epoch, operation)
                    if (webhook_journal.read(bot, manager.state_root, owner=owner) is not None
                            or close_journal.read(bot, manager.state_root, owner) is not None):
                        raise RuntimeError('target Telegram history requires reconciliation')
                    snapshot = verify_snapshot(bot, operation, epoch, key, tag, snapshot_root, owner)
                    result = apply(store, operation, epoch, tag, snapshot_root, snapshot, owner)
                    return dict(result, botId=bot, operationId=operation, executionDrained='unknown',
                                safeToActivate=False)
                finally:
                    os.close(dispatch)
        finally:
            os.close(operation_lock)
