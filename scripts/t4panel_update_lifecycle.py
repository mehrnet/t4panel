#!/usr/bin/env python3
"""Coordinate one queued update with bot lifecycle and webhook transitions."""
import fcntl
import os
import stat
import time

from t4panel_scheduler_control import control_lock
from t4panel_update_dispatch import dispatch_one
import t4panel_update_fastcgi as fastcgi


def _wait_php(manager, bot, deadline):
    runtime, gid = manager._runtime_directory(bot)
    descriptor = os.open(runtime / 'execution.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != manager.root_uid or info.st_gid != gid
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o640):
            raise ValueError('unsafe PHP execution lock')
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError('PHP did not drain before the deadline')
                time.sleep(0.05)
    finally:
        os.close(descriptor)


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
            def deliver_and_drain(*args, **kwargs):
                deadline = time.monotonic() + timeout
                status = deliver(*args, **kwargs)
                if type(status) is int and 200 <= status < 300:
                    try:
                        _wait_php(manager, bot, deadline)
                    except (OSError, ValueError, TimeoutError):
                        raise fastcgi.DeliveryUnknown('PHP completion is uncertain') from None
                return status
            return dispatch_one(store, tree_root=tree_root, socket_root=socket_root,
                                script=script, host=host, secret_token=secret_token,
                                can_run=lambda current: current == bot, timeout=timeout, deliver=deliver_and_drain,
                                remote_addr=remote_addr, query_params=query_params)
        finally:
            os.close(operation)
