#!/usr/bin/env python3
"""Capture local Bot API state only after journaled closure; not a live coordinator."""
import hmac
import os

from t4panel_lifecycle import checked_bot
from t4panel_migration_attestation import _read_fence
from t4panel_scheduler_control import control_lock
from t4panel_telegram_state_snapshot import capture
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import lock as intake_lock, paused
import t4panel_telegram_close_journal as close_journal
import t4panel_webhook_config as config
import t4panel_webhook_handoff as handoff
import t4panel_webhook_journal as webhook_journal


def closed_token(manager, bot, operation, epoch, *, config_root=config.ROOT):
    """Check the recorded closure while the caller holds the bot's lifecycle locks."""
    _read_fence(manager, bot, epoch, operation)
    client, target, secret, updates = config.load(bot, root=config_root, owner=manager.root_uid)
    tag = handoff.config_tag(client, target, secret, updates)
    prior = webhook_journal.read(bot, manager.state_root, owner=manager.root_uid)
    closed = close_journal.read(bot, manager.state_root, manager.root_uid)
    if (prior is None or prior['action'] != 'withdraw' or prior['phase'] != 'confirmed'
            or not hmac.compare_digest(prior['configTag'], tag) or closed is None
            or closed['phase'] != 'closed' or closed['operationId'] != operation
            or closed['epoch'] != epoch or not hmac.compare_digest(closed['configTag'], tag)):
        raise RuntimeError('confirmed Telegram closure is required before state capture')
    return client._token, tag


def capture_closed(store, manager, operation, epoch, key, source_root, destination_root,
                   *, service_uid, service_gid, config_root=config.ROOT):
    """Use recorded closure without contacting the Bot API again.

    The caller must fence every other process that could access the local API
    or mutate its state directory. This candidate cannot prove that condition.
    """
    checked_bot(store.bot)
    if (store.owner != manager.root_uid or not isinstance(operation, str)
            or not close_journal.HEX32.fullmatch(operation) or type(epoch) is not int
            or not 1 <= epoch <= 9_007_199_254_740_991):
        raise ValueError('invalid closed Telegram capture request')
    bot, owner = store.bot, store.owner
    with control_lock(bot, root=manager.state_root, owner=owner):
        operation_lock = manager._operation_lock(bot, blocking=False)
        try:
            state = manager.state(bot)
            if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
                raise RuntimeError('bot must remain stopped before Telegram state capture')
            with manager._wait_for_drain(bot, 0), intake_lock(bot, store.root, exclusive=True, owner=owner):
                if not paused(bot, store.root, owner=owner):
                    raise RuntimeError('update intake must remain paused before capture')
                dispatch = dispatch_lock(store)
                if dispatch is None:
                    raise RuntimeError('update dispatcher is busy')
                try:
                    token, _tag = closed_token(manager, bot, operation, epoch, config_root=config_root)
                    return capture(bot, token, operation, key, source_root, destination_root,
                                   service_uid=service_uid, service_gid=service_gid, owner=owner)
                finally:
                    os.close(dispatch)
        finally:
            os.close(operation_lock)
