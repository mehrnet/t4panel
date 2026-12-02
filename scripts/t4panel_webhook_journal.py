#!/usr/bin/env python3
"""Private durable webhook transition intents; callers must hold bot lock."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from t4panel_scheduler_owner import BOT_ID
from t4panel_webhook_transition import ACTIONS, PHASES


def open_root(root, owner=0):
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    info = os.fstat(descriptor)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != owner
            or stat.S_IMODE(info.st_mode) != 0o755 or os.path.realpath(root) != str(root)):
        os.close(descriptor)
        raise ValueError('unsafe webhook journal directory')
    return descriptor


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate webhook transition field')
        result[key] = value
    return result


@contextmanager
def lock(bot, root):
    if not isinstance(bot, str) or not BOT_ID.fullmatch(bot):
        raise ValueError('invalid bot ID')
    directory = open_root(root)
    try:
        fd = os.open(f'webhook-{bot}.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError('unsafe webhook operation lock')
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def validate(bot, data):
    if (not isinstance(data, dict) or set(data) != {'schema', 'botId', 'action', 'phase', 'operationId', 'configTag'}
            or type(data['schema']) is not int or data['schema'] != 1 or data['botId'] != bot
            or not isinstance(data['action'], str) or data['action'] not in ACTIONS
            or not isinstance(data['phase'], str) or data['phase'] not in PHASES
            or not isinstance(data['operationId'], str)
            or not re.fullmatch(r'[0-9a-f]{32}', data['operationId'])
            or not isinstance(data['configTag'], str)
            or not re.fullmatch(r'[0-9a-f]{64}', data['configTag'])):
        raise ValueError('invalid webhook transition journal')
    return data


def read(bot, root, *, owner=0):
    if not isinstance(bot, str) or not BOT_ID.fullmatch(bot):
        raise ValueError('invalid bot ID')
    directory = open_root(root, owner)
    try:
        try:
            fd = os.open(f'webhook-{bot}.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
                         | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return None
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
                raise ValueError('unsafe webhook transition journal')
            data = json.loads(os.read(fd, 4097), object_pairs_hook=unique_fields)
        finally:
            os.close(fd)
    finally:
        os.close(directory)
    return validate(bot, data)


def check_successor(previous, data):
    if previous is None:
        if data['phase'] != 'prepared':
            raise ValueError('webhook transition must start prepared')
        return
    if previous['operationId'] != data['operationId']:
        if (previous['phase'] != 'confirmed' or data['phase'] != 'prepared'
                or previous['action'] == data['action'] or previous['configTag'] != data['configTag']):
            raise ValueError('invalid next webhook transition')
        return
    allowed = {'prepared': {'prepared', 'mutating', 'conflict'},
               'mutating': {'mutating', 'confirmed', 'conflict'},
               'confirmed': {'confirmed'}, 'conflict': {'conflict'}}
    if (previous['action'] != data['action'] or previous['configTag'] != data['configTag']
            or data['phase'] not in allowed[previous['phase']]):
        raise ValueError('invalid webhook transition phase change')


def write(bot, data, root):
    if os.geteuid() != 0 or not isinstance(bot, str) or not BOT_ID.fullmatch(bot):
        raise PermissionError('webhook transition journal requires root')
    validate(bot, data)
    directory = open_root(root)
    temporary = None
    try:
        # Do not silently overwrite an unsafe journal.
        check_successor(read(bot, root), data)
        fd, temporary = tempfile.mkstemp(prefix='.webhook-transition.', dir=root)
        with os.fdopen(fd, 'w') as output:
            os.fchmod(output.fileno(), 0o600)
            json.dump(data, output, separators=(',', ':'))
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, f'webhook-{bot}.json', dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        if temporary is not None:
            try:
                Path(temporary).unlink()
            except FileNotFoundError:
                pass
        os.close(directory)
