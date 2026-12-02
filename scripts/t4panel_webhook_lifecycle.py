#!/usr/bin/env python3
"""Isolated coordination of bot lifecycle and a local webhook candidate."""
from contextlib import contextmanager
import fcntl
import os
import stat

from t4panel_lifecycle import checked_bot
from t4panel_scheduler_owner import open_root
import t4panel_webhook_handoff as handoff


@contextmanager
def coordination_lock(bot, root):
    checked_bot(bot)
    directory = open_root(root)
    try:
        fd = os.open(f'webhook-lifecycle-{bot}.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
                     | os.O_CLOEXEC, 0o600, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError('unsafe webhook lifecycle lock')
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def transition(bot, action, root, lifecycle, *, config_root, webhook=handoff.run):
    """Coordinate one test bot; the caller must not expose this to live traffic.

    This candidate cannot guarantee pending update retention or atomic external
    effects. A failed attach leaves local execution running because the remote
    mutation may still complete; a failed withdrawal leaves execution fenced.
    """
    checked_bot(bot)
    if action not in ('start', 'stop'):
        raise ValueError('invalid lifecycle action')
    with coordination_lock(bot, root):
        if action == 'stop':
            result = lifecycle.stop(bot)
            if (result.get('state') != 'stopped' or not result.get('draining')
                    or result.get('publicRoute') != 'disabled'):
                raise RuntimeError('bot did not reach a fenced stopped state')
            observed = webhook(bot, 'withdraw', root, config_root=config_root)
        else:
            result = lifecycle.start(bot)
            if (result.get('state') != 'running' or result.get('draining')
                    or result.get('publicRoute') != 'enabled'):
                raise RuntimeError('bot did not reach a running state')
            observed = webhook(bot, 'attach', root, config_root=config_root)
        if not isinstance(observed, dict) or observed.get('phase') != 'confirmed':
            raise RuntimeError('webhook transition is not confirmed')
        return result
