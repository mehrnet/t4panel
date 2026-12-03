#!/usr/bin/env python3
"""Private durable local Bot API closure journal; callers hold lifecycle locks."""
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from t4panel_webhook_config import unique_fields

PHASES = {'prepared', 'closing', 'rate_limited', 'closed', 'rejected'}
HEX32 = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)
HEX64 = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)


def _validate(bot, record):
    keys = {'schema', 'botId', 'operationId', 'epoch', 'configTag', 'phase', 'retryAt'}
    if (not isinstance(record, dict) or set(record) != keys or type(record['schema']) is not int
            or record['schema'] != 1 or record['botId'] != bot
            or not isinstance(record['operationId'], str) or not HEX32.fullmatch(record['operationId'])
            or type(record['epoch']) is not int or not 1 <= record['epoch'] <= 9_007_199_254_740_991
            or not isinstance(record['configTag'], str) or not HEX64.fullmatch(record['configTag'])
            or not isinstance(record['phase'], str) or record['phase'] not in PHASES
            or type(record['retryAt']) is not int or not 0 <= record['retryAt'] <= 9_007_199_254_740_991
            or (record['phase'] != 'rate_limited' and record['retryAt'] != 0)):
        raise ValueError('invalid Telegram closure journal')
    return record


def _directory(root, owner):
    path = Path(root)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    info = os.fstat(fd)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or stat.S_IMODE(info.st_mode) != 0o755
            or not path.is_absolute() or os.path.realpath(path) != str(path)):
        os.close(fd)
        raise ValueError('unsafe closure journal directory')
    return fd


def read(bot, root, owner):
    directory = _directory(root, owner)
    try:
        try:
            fd = os.open(f'telegram-close-{bot}.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                         dir_fd=directory)
        except FileNotFoundError:
            return None
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
                raise ValueError('unsafe closure journal')
            return _validate(bot, json.loads(os.read(fd, 4097), object_pairs_hook=unique_fields))
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def write(bot, root, owner, record):
    _validate(bot, record)
    directory = _directory(root, owner)
    temporary = None
    try:
        previous = read(bot, root, owner)
        immutable = ('botId', 'operationId', 'epoch', 'configTag')
        transitions = {'prepared': {'closing'}, 'closing': {'closed', 'rate_limited', 'rejected'},
                       'rate_limited': {'closing'}, 'closed': set(), 'rejected': set()}
        if previous is None:
            if record['phase'] != 'prepared':
                raise ValueError('closure journal must start prepared')
        elif (any(previous[key] != record[key] for key in immutable)
              or record['phase'] not in transitions[previous['phase']]):
            raise ValueError('invalid closure journal transition')
        descriptor, temporary = tempfile.mkstemp(prefix='.telegram-close-', dir=root)
        with os.fdopen(descriptor, 'wb') as output:
            os.fchmod(output.fileno(), 0o600)
            output.write((json.dumps(record, separators=(',', ':')) + '\n').encode())
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, f'telegram-close-{bot}.json', dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        os.close(directory)
