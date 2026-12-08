#!/usr/bin/env python3
"""Bot-scoped intake fence for isolated update transfer rehearsals."""
from contextlib import contextmanager
import fcntl
import os
import stat

from t4panel_lifecycle import checked_bot
from t4panel_update_store import _root


@contextmanager
def lock(bot, root, *, exclusive, owner=0):
    checked_bot(bot)
    root = _root(root, owner)
    fd = os.open(root / f'intake-{bot}.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError('unsafe update intake lock')
        fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def paused(bot, root, *, owner=0):
    checked_bot(bot)
    path = _root(root, owner) / f'intake-{bot}.paused'
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size != 0):
            raise ValueError('unsafe update intake fence')
        return True
    finally:
        os.close(fd)


def set_paused(bot, root, value, *, owner=0):
    if type(value) is not bool:
        raise ValueError('invalid intake fence state')
    with lock(bot, root, exclusive=True, owner=owner):
        root = _root(root, owner)
        path = root / f'intake-{bot}.paused'
        current = paused(bot, root, owner=owner)
        if current == value:
            return False
        if value:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        else:
            os.unlink(path)
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return True
