#!/usr/bin/env python3
"""Create and verify protected identities for bot-scoped mutation locks."""
import json
import os
import stat

from t4panel_webhook_config import unique_fields


def create(directory, bot, lock, group):
    value = {'schema': 1, 'botId': bot, 'device': lock.st_dev, 'inode': lock.st_ino}
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(bot + '.seal', flags, 0o600, dir_fd=directory)
    try:
        os.fchown(fd, 0, group)
        os.fchmod(fd, 0o640)
        content = json.dumps(value, separators=(',', ':')).encode()
        with os.fdopen(fd, 'wb', closefd=False) as target:
            target.write(content)
            target.flush()
            os.fsync(fd)
    finally:
        os.close(fd)


def verify(directory, bot, lock, owner=0):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    fd = os.open(bot + '.seal', flags, dir_fd=directory)
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != owner or before.st_nlink != 1
                or stat.S_IMODE(before.st_mode) != 0o640 or before.st_dev != os.fstat(directory).st_dev
                or not 0 < before.st_size <= 512):
            raise ValueError('unsafe mutation fence seal')
        content = os.read(fd, 513)
        after = os.fstat(fd)
        current = os.stat(bot + '.seal', dir_fd=directory, follow_symlinks=False)
        if (len(content) != before.st_size or before.st_mtime_ns != after.st_mtime_ns
                or before.st_ctime_ns != after.st_ctime_ns
                or (before.st_dev, before.st_ino) != (current.st_dev, current.st_ino)):
            raise ValueError('mutation fence seal changed')
        value = json.loads(content, object_pairs_hook=unique_fields)
        if (not isinstance(value, dict) or set(value) != {'schema', 'botId', 'device', 'inode'}
                or any(type(value[key]) is not int for key in ('schema', 'device', 'inode'))
                or value != {'schema': 1, 'botId': bot, 'device': lock.st_dev, 'inode': lock.st_ino}):
            raise ValueError('mutation fence seal mismatch')
    finally:
        os.close(fd)
    current = os.stat(bot + '.lock', dir_fd=directory, follow_symlinks=False)
    if (current.st_dev, current.st_ino) != (lock.st_dev, lock.st_ino):
        raise ValueError('mutation fence lock was replaced')
