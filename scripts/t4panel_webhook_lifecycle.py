#!/usr/bin/env python3
"""Isolated coordination of bot lifecycle and a local webhook candidate."""
from contextlib import contextmanager
import os
from pathlib import Path

from t4panel_lifecycle import checked_bot
import t4panel_webhook_handoff as handoff
from t4panel_scheduler_control import control_lock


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


def transition(bot, action, root, lifecycle, *, config_root, webhook=handoff.run):
    """Coordinate one test bot; the caller must not expose this to live traffic.

    This candidate cannot guarantee pending update retention or atomic external
    effects. A failed attach leaves local execution running because the remote
    mutation may still complete; a failed withdrawal leaves execution fenced.
    """
    checked_bot(bot)
    if action not in ('start', 'stop'):
        raise ValueError('invalid lifecycle action')
    # Lock order: scheduler control, lifecycle operation, webhook journal.
    with control_lock(bot, root=root), coordination_lock(bot, root, lifecycle):
        if action == 'stop':
            result = lifecycle._stop_locked(bot, 30)
            if (result.get('state') != 'stopped' or not result.get('draining')
                    or result.get('publicRoute') != 'disabled'):
                raise RuntimeError('bot did not reach a fenced stopped state')
            observed = webhook(bot, 'withdraw', root, config_root=config_root)
        else:
            result = lifecycle._start_locked(bot, 30)
            if (result.get('state') != 'running' or result.get('draining')
                    or result.get('publicRoute') != 'enabled'):
                raise RuntimeError('bot did not reach a running state')
            observed = webhook(bot, 'attach', root, config_root=config_root)
        if not isinstance(observed, dict) or observed.get('phase') != 'confirmed':
            raise RuntimeError('webhook transition is not confirmed')
        return result
