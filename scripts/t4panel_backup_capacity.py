#!/usr/bin/env python3
"""Bound and serialize operator test-bot backup disk usage."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat

from t4panel_telegram_install_paths import DIR, private_root

MIB = 1024 * 1024
SQL_LIMIT = 512 * MIB
ARCHIVE_LIMIT = 2048 * MIB
INBOX_LIMIT = 1024 * MIB
RESERVE = 1024 * MIB
OVERHEAD = 64 * MIB


class Capacity:
    def __init__(self, root, directory, lock):
        self.root, self.directory, self.lock = root, directory, lock
        self.sql, self.archive, self.inbox = SQL_LIMIT, ARCHIVE_LIMIT, INBOX_LIMIT
        self.reserve = RESERVE

    def verify(self, *, initial=False):
        root = private_root(self.root, 0)
        opened, current = os.fstat(self.directory), root.lstat()
        lock, named = os.fstat(self.lock), os.stat('.backup-capacity.lock', dir_fd=self.directory,
                                                   follow_symlinks=False)
        if ((opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)
                or (lock.st_dev, lock.st_ino) != (named.st_dev, named.st_ino)
                or not stat.S_ISREG(lock.st_mode) or lock.st_uid != 0 or lock.st_nlink != 1
                or stat.S_IMODE(lock.st_mode) != 0o600):
            raise ValueError('backup capacity lock or directory changed')
        info = os.fstatvfs(self.directory)
        available = info.f_bavail * info.f_frsize
        required = self.reserve + (self.archive + max(self.sql, self.inbox) + OVERHEAD if initial else 0)
        if available < required:
            raise RuntimeError('insufficient free disk space for a bounded backup')


@contextmanager
def slot(parent):
    root = private_root(Path(parent), 0)
    directory = os.open(root, DIR)
    try:
        lock = os.open('.backup-capacity.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                       0o600, dir_fd=directory)
        try:
            info = os.fstat(lock)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_dev != os.fstat(directory).st_dev):
                raise ValueError('unsafe backup capacity lock')
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            capacity = Capacity(root, directory, lock)
            capacity.verify(initial=True)
            yield capacity
        finally:
            os.close(lock)
    finally:
        os.close(directory)
