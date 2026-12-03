#!/usr/bin/env python3
"""Isolated coordination of bot lifecycle and a local webhook candidate."""
from contextlib import contextmanager
import os
from pathlib import Path

from t4panel_lifecycle import checked_bot
import t4panel_webhook_handoff as handoff
import t4panel_webhook_journal as journal
import t4panel_update_health as update_health
from t4panel_scheduler_control import control_lock
from t4panel_migration_fence import assert_unfenced_root
import t4panel_telegram_close_journal as close_journal


@contextmanager
def coordination_lock(bot, root, lifecycle):
    checked_bot(bot)
    if Path(root) != lifecycle.state_root:
        raise ValueError('lifecycle and webhook state roots differ')
    fd = lifecycle._operation_lock(bot, blocking=False)
    try:
        yield
    finally:
        os.close(fd)


def transition(bot, action, root, lifecycle, *, config_root, webhook=handoff.run_locked,
               preflight=handoff.preflight, receiver_ready=update_health.check):
    """Coordinate one test bot; the caller must not expose this to live traffic.

    This candidate cannot guarantee pending update retention or atomic external
    effects. A failed attach leaves local execution fenced because the remote
    mutation may still complete; a failed withdrawal also leaves it fenced.
    """
    checked_bot(bot)
    if action not in ('start', 'stop'):
        raise ValueError('invalid lifecycle action')
    # Lock order: scheduler control, lifecycle operation, webhook journal.
    with control_lock(bot, root=root), coordination_lock(bot, root, lifecycle):
        assert_unfenced_root(Path(root), bot)
        if close_journal.read(bot, root, 0) is not None:
            raise RuntimeError('Telegram closure has begun; webhook calls are fenced')
        intended = 'withdraw' if action == 'stop' else 'attach'
        with journal.lock(bot, root):
            previous = journal.read(bot, root)
            if previous is not None and (previous['phase'] in ('mutating', 'conflict')
                    or (previous['action'] != intended and previous['phase'] != 'confirmed')):
                raise handoff.HandoffPending('webhook transition requires reconciliation')
            preflight(bot, intended, previous, config_root=config_root)
            if action == 'start':
                receiver_ready(bot, webhook_root=config_root)
        if action == 'stop':
            result = lifecycle._stop_locked(bot, 30)
            if (result.get('state') != 'stopped' or not result.get('draining')
                    or result.get('publicRoute') != 'disabled'):
                raise RuntimeError('bot did not reach a fenced stopped state')
            observed = webhook(bot, 'withdraw', root, config_root=config_root)
        else:
            result = lifecycle._start_with_webhook_locked(
                bot, 30, lambda: webhook(bot, 'attach', root, config_root=config_root))
            if (result.get('state') != 'running' or result.get('draining')
                    or result.get('publicRoute') != 'enabled'):
                raise RuntimeError('bot did not reach a running state')
            observed = {'phase': 'confirmed'}
        if not isinstance(observed, dict) or observed.get('phase') != 'confirmed':
            raise RuntimeError('webhook transition is not confirmed')
        return result
