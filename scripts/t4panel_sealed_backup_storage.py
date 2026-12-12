#!/usr/bin/env python3
"""Private staging, cooperating serialization and bounded disk checks."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat

from t4panel_sealed_backup_frame import entries, has_journal
from t4panel_telegram_install_paths import DIR, private_root

RESERVE = 1024 * 1024 * 1024
OVERHEAD = 16 * 1024 * 1024


@contextmanager
def slot(parent, required):
    root = private_root(Path(parent), 0)
    directory = os.open(root, DIR)
    try:
        lock = os.open('.sealed-backup.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                       0o600, dir_fd=directory)
        try:
            info = os.fstat(lock)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_dev != os.fstat(directory).st_dev):
                raise ValueError('unsafe sealed backup lock')
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            def check(initial=False):
                current = private_root(root, 0).stat()
                named_lock = os.stat('.sealed-backup.lock', dir_fd=directory, follow_symlinks=False)
                if (current.st_dev, current.st_ino) != (os.fstat(directory).st_dev, os.fstat(directory).st_ino):
                    raise ValueError('backup destination changed')
                if (named_lock.st_dev, named_lock.st_ino) != (info.st_dev, info.st_ino):
                    raise ValueError('backup serialization lock changed')
                fs = os.fstatvfs(directory)
                minimum = RESERVE + (required + OVERHEAD if initial else 0)
                if fs.f_bavail * fs.f_frsize < minimum:
                    raise RuntimeError('insufficient free disk space')
            check(initial=True)
            yield directory, check
        finally:
            os.close(lock)
    finally:
        os.close(directory)


def set_size(root, bot):
    root = private_root(Path(root), 0)
    total = 0
    for name, limit in entries(bot, has_journal(root)):
        path = root / name
        private_root(path.parent, 0)
        info = path.stat(follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or not 0 < info.st_size <= limit):
            raise ValueError('unsafe backup file')
        total += info.st_size
    return total + 4096


def encrypted_size(path, limit):
    path = Path(path)
    private_root(path.parent, 0)
    info = path.stat(follow_symlinks=False)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600 or not 0 < info.st_size <= limit):
        raise ValueError('unsafe encrypted backup')
    return info.st_size
