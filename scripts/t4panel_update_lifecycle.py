#!/usr/bin/env python3
"""Coordinate one queued update with bot lifecycle and webhook transitions."""
import os

from t4panel_scheduler_control import control_lock
from t4panel_update_dispatch import dispatch_one
import t4panel_update_fastcgi as fastcgi


def dispatch_guarded(store, manager, *, tree_root, socket_root, script, host, secret_token,
                     timeout=30, deliver=fastcgi.post, remote_addr='127.0.0.1', query_params=None):
    """Keep the bot's lifecycle stable while an update is dispatched."""
    if store.owner != manager.root_uid:
        raise ValueError('inbox and lifecycle owners differ')
    bot = store.bot
    with control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        operation = manager._operation_lock(bot, blocking=False)
        try:
            manager._check_webhook_transition(bot)
            state = manager.state(bot)
            if (state['state'] != 'running' or state['draining']
                    or state['publicRoute'] != 'enabled'):
                return {'state': 'stopped'}
            return dispatch_one(store, tree_root=tree_root, socket_root=socket_root,
                                script=script, host=host, secret_token=secret_token,
                                can_run=lambda current: current == bot, timeout=timeout, deliver=deliver,
                                remote_addr=remote_addr, query_params=query_params)
        finally:
            os.close(operation)
