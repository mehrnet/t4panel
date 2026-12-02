#!/usr/bin/env python3
"""Ephemeral bot-scoped update-worker observations, never authoritative state."""
import json
import os
from pathlib import Path
import stat
import tempfile
import time

from t4panel_lifecycle import checked_bot
from t4panel_update_store import InboxError, _root
from t4panel_webhook_config import unique_fields

STATES = frozenset(('starting', 'running', 'succeeded', 'idle', 'waiting', 'stopped', 'busy', 'retryable',
                    'configuration_error', 'uncertain', 'blocked_uncertain', 'blocked_inflight',
                    'lease_lost', 'unavailable', 'offline'))
MAX_AGE = 60


def publish(root, bot, state, *, owner=0, clock=time.time):
    checked_bot(bot)
    if state not in STATES:
        raise ValueError('invalid update worker state')
    root = _root(root, owner)
    content = (json.dumps({'schema': 1, 'botId': bot, 'state': state, 'updatedAt': int(clock())},
                          separators=(',', ':')) + '\n').encode()
    fd, temporary = tempfile.mkstemp(prefix=f'.{bot}.', dir=root)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb', closefd=False) as output:
            output.write(content)
            output.flush()
        os.replace(temporary, root / (bot + '.json'))
    finally:
        os.close(fd)
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def observe(root, bot, *, owner=0, clock=time.time):
    checked_bot(bot)
    try:
        path = _root(root, owner) / (bot + '.json')
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
                return {'state': 'unknown', 'updatedAt': None}
            with os.fdopen(fd, 'rb', closefd=False) as source:
                data = json.loads(source.read(4097), object_pairs_hook=unique_fields)
        finally:
            os.close(fd)
        if (not isinstance(data, dict) or set(data) != {'schema', 'botId', 'state', 'updatedAt'}
                or type(data['schema']) is not int or data['schema'] != 1 or data['botId'] != bot
                or data['state'] not in STATES or type(data['updatedAt']) is not int
                or not 0 <= int(clock()) - data['updatedAt'] <= MAX_AGE):
            return {'state': 'unknown', 'updatedAt': None}
        return {'state': data['state'], 'updatedAt': data['updatedAt']}
    except (OSError, ValueError, TypeError, InboxError):
        return {'state': 'unknown', 'updatedAt': None}
