#!/usr/bin/env python3
"""Offline target install under the candidate lifecycle and inbox fences."""
import os

from t4panel_lifecycle import checked_bot
from t4panel_migration_attestation import _read_fence
from t4panel_scheduler_control import control_lock
from t4panel_telegram_state_install import _validate, install
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import lock as intake_lock, paused
import t4panel_telegram_close_journal as close_journal
import t4panel_webhook_journal as webhook_journal


def install_fenced(store, manager, token, operation, epoch, key, tag, archive, staging, journals, target, *,
                   service_uid, service_gid):
    """Keep the target stopped, drained, paused and migration-fenced during install.

    This does not fence direct local Bot API callers, prove source closure or
    consult the central ownership authority. The caller must establish those
    conditions independently and must not start a service on this result alone.
    """
    bot, owner = store.bot, manager.root_uid
    checked_bot(bot)
    if owner != 0 or store.owner != owner:
        raise ValueError('invalid Telegram installation owner')
    _validate(bot, token, operation, epoch, key, tag, service_uid, service_gid, owner)
    with control_lock(bot, root=manager.state_root, owner=owner):
        operation_lock = manager._operation_lock(bot, blocking=False)
        try:
            state = manager.state(bot)
            if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
                raise RuntimeError('target must remain stopped before Telegram state installation')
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
                        raise RuntimeError('target Telegram history requires reconciliation before installation')
                    return install(bot, token, operation, epoch, key, tag, archive, staging, journals, target,
                                   service_uid=service_uid, service_gid=service_gid, owner=owner)
                finally:
                    os.close(dispatch)
        finally:
            os.close(operation_lock)
