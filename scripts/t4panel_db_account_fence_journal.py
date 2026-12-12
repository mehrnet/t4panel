#!/usr/bin/env python3
"""Root-owned, operation-bound intent for a test-bot database account fence."""
import fcntl
import json
import os
from pathlib import Path
import secrets
import stat

from t4panel_webhook_config import unique_fields


def open_root(root):
    root = Path(root)
    if not root.is_absolute() or os.path.realpath(root) != str(root):
        raise ValueError('unsafe database fence journal path')
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        verify_root(root, fd)
    except BaseException:
        os.close(fd)
        raise
    return fd


def verify_root(root, fd):
    root = Path(root)
    if not root.is_absolute() or os.path.realpath(root) != str(root):
        raise ValueError('unsafe database fence journal path')
    for path in (root, *root.parents):
        info = path.lstat()
        sticky = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
                or (info.st_mode & 0o022 and (path == root or not sticky))):
            raise ValueError('unsafe database fence journal ancestor')
    opened, current = os.fstat(fd), root.lstat()
    if (not stat.S_ISDIR(current.st_mode) or current.st_uid != 0 or stat.S_IMODE(current.st_mode) != 0o700
            or (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)):
        raise ValueError('database fence journal directory changed')


def lock(root, bot, *, create=True):
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | (os.O_CREAT if create else 0)
    fd = os.open(bot + '.lock', flags, 0o600, dir_fd=root)
    try:
        info, current = os.fstat(fd), os.stat(bot + '.lock', dir_fd=root, follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino)):
            raise ValueError('unsafe database fence lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def read(root, bot):
    try:
        fd = os.open(bot + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=root)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or not 0 < info.st_size <= 8192):
            raise ValueError('unsafe database fence journal')
        data = os.read(fd, 8193)
        after = os.fstat(fd)
        current = os.stat(bot + '.json', dir_fd=root, follow_symlinks=False)
        stamp = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        if len(data) != info.st_size or stamp(info) != stamp(after) or stamp(info) != stamp(current):
            raise ValueError('database fence journal changed while reading')
        return json.loads(data, object_pairs_hook=unique_fields)
    finally:
        os.close(fd)


def write(root, bot, value, *, first=False):
    data = (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode()
    if len(data) > 8192:
        raise ValueError('database fence journal exceeds limit')
    temporary = '.fence-' + secrets.token_hex(16)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                 0o600, dir_fd=root)
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        if first:
            os.link(temporary, bot + '.json', src_dir_fd=root, dst_dir_fd=root, follow_symlinks=False)
            os.unlink(temporary, dir_fd=root)
        else:
            os.replace(temporary, bot + '.json', src_dir_fd=root, dst_dir_fd=root)
        os.fsync(root)
    finally:
        try:
            os.unlink(temporary, dir_fd=root)
        except FileNotFoundError:
            pass
