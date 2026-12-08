#!/usr/bin/env python3
"""Remove only bounded private staging for one interrupted recovery set."""
import os
import re
import stat

from t4panel_backup_auth import MAX_ARCHIVE
from t4panel_backup_paths import mount_id, require_mount
from t4panel_recovery_pair import MAX_RECEIPT
from t4panel_telegram_install_paths import DIR
from t4panel_update_tls import MAX_DATABASE
from t4panel_write_transfer_format import MAX_BYTES

TOKEN = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)


def files(bot):
    return {'recovery': {'backup': {'backup.tar.gz': MAX_ARCHIVE, 'receipt.json': 4096},
                         'journal.json': MAX_BYTES, 'pair.json': MAX_RECEIPT},
            'inbox': {'manifest.json': 4096, f'updates-{bot}.sqlite3': MAX_DATABASE,
                      f'updates-{bot}.seal': 65}, 'set.json': 4096}


def remove_file(parent, name, limit, mount):
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    try:
        info, named = os.fstat(fd), os.stat(name, dir_fd=parent, follow_symlinks=False)
        require_mount(fd, mount)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > limit
                or (info.st_dev, info.st_ino) != (named.st_dev, named.st_ino)):
            raise ValueError('unsafe recovery staging file')
    finally:
        os.close(fd)
    os.unlink(name, dir_fd=parent)


def remove_directory(parent, name, allowed, mount):
    fd = os.open(name, DIR, dir_fd=parent)
    try:
        info, named = os.fstat(fd), os.stat(name, dir_fd=parent, follow_symlinks=False)
        require_mount(fd, mount)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o700
                or (info.st_dev, info.st_ino) != (named.st_dev, named.st_ino)):
            raise ValueError('unsafe recovery staging directory')
        entries = os.listdir(fd)
        if any(entry not in allowed for entry in entries):
            raise ValueError('unexpected recovery staging content')
        for entry in entries:
            spec = allowed[entry]
            if isinstance(spec, dict):
                remove_directory(fd, entry, spec, mount)
            else:
                remove_file(fd, entry, spec, mount)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.rmdir(name, dir_fd=parent)


def clean_stages(root, bot, operation):
    prefix = f'.incoming-recovery-inbox-{bot}-{operation}-'
    parent = os.open(root, DIR)
    try:
        mount = mount_id(parent)
        names = [name for name in os.listdir(parent) if name.startswith(prefix)]
        if len(names) > 512 or any(not TOKEN.fullmatch(name[len(prefix):]) for name in names):
            raise ValueError('invalid recovery staging name')
        for name in names:
            remove_directory(parent, name, {'tree': files(bot)}, mount)
        os.fsync(parent)
    finally:
        os.close(parent)
