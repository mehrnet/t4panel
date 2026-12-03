#!/usr/bin/env python3
"""Offline journaled local Bot API closure; no target activation or state transfer."""
import hmac
import os
import time

from t4panel_lifecycle import checked_bot
from t4panel_local_webhook import WebhookRateLimited, WebhookRejected
from t4panel_migration_attestation import _read_fence
from t4panel_scheduler_control import control_lock
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import lock as intake_lock, paused
import t4panel_telegram_close_journal as close_journal
import t4panel_webhook_config as config
import t4panel_webhook_handoff as handoff
import t4panel_webhook_journal as webhook_journal


class ClosePending(RuntimeError):
    """Closure is unresolved and must not be retried automatically."""


class CloseDeferred(RuntimeError):
    """The local server definitely rejected closure with a retry delay."""
    def __init__(self, retry_after):
        super().__init__('local Telegram closure is rate limited')
        self.retry_after = retry_after


def close_fenced(store, manager, operation, epoch, *, config_root=config.ROOT, clock=time.time):
    """Close one stopped test bot; a lost response remains durably unresolved.

    Callers must also ensure no other process can address this bot on the local
    API. This candidate does not prove that condition or transfer Bot API state.
    """
    checked_bot(store.bot)
    if (store.owner != manager.root_uid or not isinstance(operation, str)
            or not close_journal.HEX32.fullmatch(operation) or type(epoch) is not int
            or not 1 <= epoch <= 9_007_199_254_740_991):
        raise ValueError('invalid local Telegram closure request')
    bot, owner = store.bot, store.owner
    with control_lock(bot, root=manager.state_root, owner=owner):
        operation_lock = manager._operation_lock(bot, blocking=False)
        try:
            state = manager.state(bot)
            if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
                raise RuntimeError('bot must be stopped before Telegram closure')
            with manager._wait_for_drain(bot, 0), intake_lock(bot, store.root, exclusive=True, owner=owner):
                if not paused(bot, store.root, owner=owner):
                    raise RuntimeError('update intake must be paused before Telegram closure')
                dispatch = dispatch_lock(store)
                if dispatch is None:
                    raise RuntimeError('update dispatcher is busy')
                try:
                    _read_fence(manager, bot, epoch, operation)
                    return _close(store, manager, operation, epoch, config_root, clock)
                finally:
                    os.close(dispatch)
        finally:
            os.close(operation_lock)


def _close(store, manager, operation, epoch, config_root, clock):
    bot, owner, root = store.bot, store.owner, manager.state_root
    client, target, secret, updates = config.load(bot, root=config_root, owner=owner)
    tag = handoff.config_tag(client, target, secret, updates)
    prior = webhook_journal.read(bot, root, owner=owner)
    if (prior is None or prior['action'] != 'withdraw' or prior['phase'] != 'confirmed'
            or not hmac.compare_digest(prior['configTag'], tag)):
        raise ClosePending('withdrawn webhook is not confirmed')
    record = close_journal.read(bot, root, owner)
    if record is None:
        record = {'schema': 1, 'botId': bot, 'operationId': operation, 'epoch': epoch,
                  'configTag': tag, 'phase': 'prepared', 'retryAt': 0}
        close_journal.write(bot, root, owner, record)
    if (record['operationId'] != operation or record['epoch'] != epoch
            or not hmac.compare_digest(record['configTag'], tag)):
        raise ClosePending('Telegram closure belongs to another operation')
    if record['phase'] == 'closed':
        return {'botId': bot, 'operationId': operation, 'phase': 'closed'}
    if record['phase'] in ('closing', 'rejected'):
        raise ClosePending('Telegram closure requires reconciliation')
    now = int(clock())
    if now < 0 or now > 9_007_199_254_740_000:
        raise ValueError('invalid closure clock')
    if record['phase'] == 'rate_limited' and record['retryAt'] > now:
        raise CloseDeferred(record['retryAt'] - now)
    record.update(phase='closing', retryAt=0)
    close_journal.write(bot, root, owner, record)
    try:
        client.close()
    except WebhookRateLimited as error:
        record.update(phase='rate_limited', retryAt=int(clock()) + error.retry_after)
        close_journal.write(bot, root, owner, record)
        raise CloseDeferred(error.retry_after) from None
    except WebhookRejected:
        record.update(phase='rejected', retryAt=0)
        close_journal.write(bot, root, owner, record)
        raise ClosePending('local Telegram server rejected closure') from None
    record.update(phase='closed', retryAt=0)
    close_journal.write(bot, root, owner, record)
    return {'botId': bot, 'operationId': operation, 'phase': 'closed'}
