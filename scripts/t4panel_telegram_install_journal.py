#!/usr/bin/env python3
"""Private journal for offline Bot API state installation; caller holds its lock."""
import json
import os
import re
import stat
import tempfile

from t4panel_telegram_state_snapshot import TEST_BOTS, _private_directory
from t4panel_webhook_config import unique_fields

HEX32 = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)
HEX64 = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)


def validate(bot, record):
    keys = {'schema', 'botId', 'operationId', 'epoch', 'tag', 'identityTag', 'phase', 'serviceUid', 'serviceGid',
            'targetDevice', 'targetInode', 'treeDevice', 'treeInode'}
    if (bot not in TEST_BOTS or not isinstance(record, dict) or set(record) != keys
            or type(record['schema']) is not int or record['schema'] != 1 or record['botId'] != bot
            or not isinstance(record['operationId'], str) or not HEX32.fullmatch(record['operationId'])
            or not isinstance(record['tag'], str) or not HEX64.fullmatch(record['tag'])
            or not isinstance(record['identityTag'], str) or not HEX64.fullmatch(record['identityTag'])
            or record['phase'] not in ('prepared', 'installed')):
        raise ValueError('invalid Telegram installation journal')
    for name in ('targetInode', 'treeInode'):
        if type(record[name]) is not int or not 1 <= record[name] <= 18_446_744_073_709_551_615:
            raise ValueError('invalid Telegram installation journal')
    for name in ('targetDevice', 'treeDevice'):
        if type(record[name]) is not int or not 0 <= record[name] <= 18_446_744_073_709_551_615:
            raise ValueError('invalid Telegram installation journal')
    for name, maximum in (('epoch', 9_007_199_254_740_991), ('serviceUid', 4294967294),
                          ('serviceGid', 4294967294)):
        if type(record[name]) is not int or not 1 <= record[name] <= maximum:
            raise ValueError('invalid Telegram installation journal')
    return record


def read(root, bot, owner):
    root = _private_directory(root, owner)
    if bot not in TEST_BOTS:
        raise ValueError('invalid Telegram installation identity')
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        try:
            fd = os.open(f'telegram-install-{bot}.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                         dir_fd=directory)
        except FileNotFoundError:
            return None
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
                raise ValueError('unsafe Telegram installation journal')
            return validate(bot, json.loads(os.read(fd, 4097), object_pairs_hook=unique_fields))
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def write(root, bot, owner, record, *, initial):
    """Publish a durable prepared or installed record under an existing bot lock."""
    root = _private_directory(root, owner)
    validate(bot, record)
    previous = read(root, bot, owner)
    if initial:
        if previous is not None or record['phase'] != 'prepared':
            raise FileExistsError('Telegram installation already has a journal')
    elif previous is None or previous['phase'] != 'prepared' or record != dict(previous, phase='installed'):
        raise ValueError('invalid Telegram installation transition')
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix='.telegram-install-', dir=root)
        with os.fdopen(descriptor, 'wb') as output:
            os.fchmod(output.fileno(), 0o600)
            output.write((json.dumps(record, separators=(',', ':')) + '\n').encode())
            output.flush()
            os.fsync(output.fileno())
        name = f'telegram-install-{bot}.json'
        if initial:
            os.link(temporary, name, dst_dir_fd=directory, follow_symlinks=False)
            os.unlink(temporary)
            temporary = None
        else:
            os.replace(temporary, name, dst_dir_fd=directory)
            temporary = None
        os.fsync(directory)
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        os.close(directory)
