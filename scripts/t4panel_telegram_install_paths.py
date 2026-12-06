#!/usr/bin/env python3
"""Pin protected offline installation directories and publish without replacement."""
import ctypes
import errno
import os
from pathlib import Path
import stat

from t4panel_telegram_state_snapshot import _private_directory

DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def trusted_ancestors(path, owner):
    for parent in Path(path).parents:
        info = parent.lstat()
        sticky = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, owner)
                or (info.st_mode & 0o022 and not sticky)):
            raise ValueError('unsafe Telegram installation directory ancestor')


def private_root(path, owner):
    root = _private_directory(path, owner)
    trusted_ancestors(root, owner)
    return root


def target_root(path, uid, gid, owner):
    root = Path(path)
    if not root.is_absolute() or os.path.realpath(root) != str(root):
        raise ValueError('unsafe Telegram target root')
    trusted_ancestors(root, owner)
    fd = os.open(root, DIR)
    try:
        check_target(fd, root, uid, gid, owner)
        return root, fd
    except BaseException:
        os.close(fd)
        raise


def check_target(fd, root, uid, gid, owner):
    trusted_ancestors(root, owner)
    if os.path.realpath(root) != str(root):
        raise ValueError('Telegram target root changed')
    opened, named = os.fstat(fd), root.lstat()
    if (not stat.S_ISDIR(opened.st_mode) or not stat.S_ISDIR(named.st_mode)
            or (opened.st_uid, opened.st_gid) != (uid, gid) or opened.st_mode & 0o022
            or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)):
        raise ValueError('unsafe or changed Telegram target root')
    return opened


def open_stage_directory(root, bot, operation, owner):
    root = private_root(root, owner)
    parent = os.open(root, DIR)
    try:
        fd = os.open(f'telegram-state-{bot}-{operation}', DIR, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        info = os.fstat(fd)
        if info.st_uid != owner or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError('unsafe Telegram staging directory')
        return fd
    except BaseException:
        os.close(fd)
        raise


def open_staged(root, bot, operation, uid, gid, owner):
    fd = open_stage_directory(root, bot, operation, owner)
    try:
        info = os.fstat(fd)
        tree = os.open('tree', DIR, dir_fd=fd)
        try:
            data = os.fstat(tree)
            if ((data.st_uid, data.st_gid) != (uid, gid) or stat.S_IMODE(data.st_mode) != 0o700
                    or data.st_dev != info.st_dev):
                raise ValueError('unsafe Telegram staging tree')
            return fd, data
        finally:
            os.close(tree)
    except BaseException:
        os.close(fd)
        raise


def publish_new(source_fd, target_fd, token):
    """Use pinned directory descriptors and Linux RENAME_NOREPLACE."""
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(source_fd, b'tree', target_fd, os.fsencode(token), 1) != 0:
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            raise FileExistsError('Telegram target already exists')
        raise OSError(code, 'Telegram state publication failed')
