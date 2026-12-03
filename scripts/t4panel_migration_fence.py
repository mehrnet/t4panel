#!/usr/bin/env python3
"""Offline persistent start fence; no automatic release or ownership transfer."""
import json
import os
import re

from t4panel_scheduler_control import control_lock

BOT = re.compile(r'[1-9][0-9]{0,19}\Z', re.ASCII)
OPERATION = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)


def _path(manager, bot):
    if not isinstance(bot, str) or not BOT.fullmatch(bot):
        raise ValueError('invalid bot ID')
    manager._state_path(bot)
    return manager.state_root / (bot + '.migration-fence')


def assert_unfenced(manager, bot):
    """Treat every existing marker, including a corrupt or symlinked one, as fenced."""
    _path(manager, bot)
    assert_unfenced_root(manager.state_root, bot)


def assert_unfenced_root(root, bot):
    if not isinstance(bot, str) or not BOT.fullmatch(bot):
        raise ValueError('invalid bot ID')
    marker = root / (bot + '.migration-fence')
    intent = root / (bot + '.migration-intent')
    if os.path.lexists(marker) or os.path.lexists(intent):
        raise RuntimeError('bot is fenced for migration')


def protect(manager, bot, epoch, operation):
    """Install a durable fence only while the bot is stopped and drained."""
    # Validate the pilot scope before creating a per-bot lock or marker.
    manager.state(bot)
    if (type(epoch) is not int or not 1 <= epoch <= 9_007_199_254_740_991
            or not isinstance(operation, str) or not OPERATION.fullmatch(operation)):
        raise ValueError('invalid migration fence')
    path = _path(manager, bot)
    with control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        lock = manager._operation_lock(bot, blocking=False)
        try:
            state = manager.state(bot)
            if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
                raise RuntimeError('bot must be stopped before migration fencing')
            with manager._wait_for_drain(bot, 0):
                content = (json.dumps({'schema': 1, 'botId': bot, 'epoch': epoch, 'operation': operation},
                                      separators=(',', ':')) + '\n').encode()
                descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
                try:
                    if os.write(descriptor, content) != len(content):
                        raise OSError('incomplete migration fence')
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
                directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        finally:
            os.close(lock)
    return {'botId': bot, 'epoch': epoch, 'operation': operation, 'fenced': True}
