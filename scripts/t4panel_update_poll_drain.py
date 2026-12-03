#!/usr/bin/env python3
"""Offline local Bot API drain; persists each update before confirming its offset."""
import os
from time import monotonic

from t4panel_scheduler_control import control_lock
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import lock as intake_lock, paused
import t4panel_telegram_close_journal as close_journal


def drain(store, manager, client, *, max_updates=1000, max_seconds=30):
    """Bound polling between requests; an in-flight call may use its own timeout.

    The result is never proof that no later Telegram updates exist.
    """
    if (store.owner != manager.root_uid or type(max_updates) is not int
            or not 1 <= max_updates <= 1000 or type(max_seconds) not in (int, float)
            or not 1 <= max_seconds <= 300 or client._token.split(':', 1)[0] != store.bot):
        raise ValueError('invalid local update drain')
    bot, offset, observed = store.bot, None, 0
    deadline = monotonic() + max_seconds
    with control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        operation = manager._operation_lock(bot, blocking=False)
        try:
            state = manager.state(bot)
            if (state['state'] != 'stopped' or not state['draining']
                    or state['publicRoute'] != 'disabled'):
                raise RuntimeError('bot must be stopped before polling updates')
            with manager._wait_for_drain(bot, 0), intake_lock(bot, store.root, exclusive=True, owner=store.owner):
                if not paused(bot, store.root, owner=store.owner):
                    raise RuntimeError('update intake must be paused before polling')
                lock = dispatch_lock(store)
                if lock is None:
                    raise RuntimeError('update dispatcher is busy')
                try:
                    if close_journal.read(bot, manager.state_root, store.owner) is not None:
                        raise RuntimeError('Telegram closure has begun; polling is fenced')
                    if client.info()['url']:
                        raise RuntimeError('local webhook must be withdrawn before polling')
                    while True:
                        if monotonic() >= deadline:
                            return {'botId': bot, 'observed': observed, 'observedEmpty': False}
                        update = client.next(offset)
                        if update is None:
                            return {'botId': bot, 'observed': observed, 'observedEmpty': True}
                        store.enqueue(update)
                        observed += 1
                        if observed > max_updates:
                            return {'botId': bot, 'observed': observed, 'observedEmpty': False}
                        offset = update['update_id'] + 1
                finally:
                    os.close(lock)
        finally:
            os.close(operation)
