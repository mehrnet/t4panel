#!/usr/bin/env python3
"""Root-owned, restartable staging for guarded agent configuration files."""
import ctypes
import os
from pathlib import Path
import stat

from t4panel_database_registry_writer import directory


def stage(path):
    return path.with_name('.guard-upgrade-' + path.name + '.stage')


def read(path, mode, *, missing=False, empty=False):
    path = Path(path)
    parent = directory(path.parent, 0)
    try:
        try:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=parent)
        except FileNotFoundError:
            if missing:
                return None
            raise
        try:
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or before.st_nlink != 1
                    or stat.S_IMODE(before.st_mode) != mode or before.st_size > 8192
                    or (not empty and before.st_size == 0)):
                raise ValueError('unsafe guarded upgrade file')
            value = os.read(fd, 8193)
            after = os.fstat(fd)
            named = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            stamp = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
            if len(value) != before.st_size or stamp(before) != stamp(after) or stamp(before) != stamp(named):
                raise ValueError('guarded upgrade file changed')
            return value
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def rename_new(parent, source, target):
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(parent, os.fsencode(source), parent, os.fsencode(target), 1) != 0:
        code = ctypes.get_errno()
        raise OSError(code, 'guarded upgrade publication failed')


def publish(path, value, mode, *, replace, fault=lambda _stage: None, label='file'):
    parent = directory(path.parent, 0)
    temporary = stage(path).name
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     mode, dir_fd=parent)
        try:
            os.fchmod(fd, mode)
            fault(label + ':opened')
            if os.write(fd, value) != len(value):
                raise OSError('incomplete guarded upgrade file')
            os.fsync(fd)
            fault(label + ':staged')
        finally:
            os.close(fd)
        if replace:
            os.replace(temporary, path.name, src_dir_fd=parent, dst_dir_fd=parent)
        else:
            rename_new(parent, temporary, path.name)
        os.fsync(parent)
        fault(label + ':published')
    finally:
        os.close(parent)


def remove(path, expected, mode):
    current = read(path, mode, missing=True)
    if current is None:
        return
    if current != expected:
        raise ValueError('guarded upgrade file was replaced')
    parent = directory(path.parent, 0)
    try:
        os.unlink(path.name, dir_fd=parent)
        os.fsync(parent)
    finally:
        os.close(parent)


def clean_stage(path, expected, mode):
    temporary = stage(path)
    value = read(temporary, mode, missing=True, empty=True)
    if value is None:
        return
    if not any(item.startswith(value) for item in expected):
        raise ValueError('unrecognized guarded upgrade stage')
    parent = directory(path.parent, 0)
    try:
        os.unlink(temporary.name, dir_fd=parent)
        os.fsync(parent)
    finally:
        os.close(parent)
