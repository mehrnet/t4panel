#!/usr/bin/env python3
"""Offline per-bot epoch file CAS; does not change central ownership or runtime."""
import fcntl
import os
from pathlib import Path
import secrets
import stat

from t4panel_lifecycle import checked_bot

MAX_EPOCH = 9_007_199_254_740_991


def _directory(root, owner):
    root = Path(root)
    info = root.lstat()
    if (not root.is_absolute() or os.path.realpath(root) != str(root) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != owner or info.st_mode & 0o022):
        raise ValueError('unsafe epoch directory')
    return root


def _read(path, owner):
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o644 or info.st_size > 22):
            raise ValueError('unsafe epoch file')
        value = os.read(descriptor, 23)
        try:
            epoch = int(value)
        except ValueError:
            raise ValueError('invalid epoch file') from None
        if not 1 <= epoch <= MAX_EPOCH or value != f'{epoch}\n'.encode('ascii'):
            raise ValueError('invalid epoch file')
        return epoch
    finally:
        os.close(descriptor)


def set_epoch(bot, root, expected, target, *, owner=0):
    """Atomically provision or advance one epoch; an uncertain sync requires reread."""
    checked_bot(bot)
    if (type(target) is not int or not 1 <= target <= MAX_EPOCH
            or (expected is not None and (type(expected) is not int or expected < 1
                                          or target != expected + 1))):
        raise ValueError('invalid epoch change')
    root = _directory(root, owner)
    lock = os.open(root / (bot + '.lock'), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(lock)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError('unsafe epoch lock')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if _read(root / (bot + '.epoch'), owner) != expected:
            raise RuntimeError('epoch changed or was not provisioned')
        temporary = root / ('.' + bot + '.' + secrets.token_hex(16))
        created = False
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
            created = True
            try:
                os.fchmod(descriptor, 0o644)
                content = f'{target}\n'.encode('ascii')
                if os.write(descriptor, content) != len(content):
                    raise OSError('incomplete epoch write')
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            os.replace(temporary, root / (bot + '.epoch'))
            directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if created and os.path.lexists(temporary):
                os.unlink(temporary)
        return {'botId': bot, 'epoch': target}
    finally:
        os.close(lock)
