#!/usr/bin/env python3
"""Remove only interrupted staging directories for one offline recovery set."""
import os
import re
import stat

from t4panel_telegram_install_paths import DIR
from t4panel_write_transfer_format import MAX_BYTES
from t4panel_recovery_pair import MAX_RECEIPT

TOKEN = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)
LIMITS = {'pair.json': MAX_RECEIPT, 'journal.json': MAX_BYTES}


def open_directory(parent, name, device):
    descriptor = os.open(name, DIR, dir_fd=parent)
    info = os.fstat(descriptor)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o700
            or info.st_dev != device):
        os.close(descriptor)
        raise ValueError('unsafe recovery staging directory')
    return descriptor


def remove_tree(stage, device):
    tree = open_directory(stage, 'tree', device)
    try:
        names = os.listdir(tree)
        if any(name not in LIMITS for name in names):
            raise ValueError('unexpected recovery staging entry')
        for name in names:
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=tree)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_dev != device
                        or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > LIMITS[name]):
                    raise ValueError('unsafe recovery staging file')
            finally:
                os.close(fd)
            os.unlink(name, dir_fd=tree)
        os.fsync(tree)
    finally:
        os.close(tree)
    os.rmdir('tree', dir_fd=stage)
    os.fsync(stage)


def clean_stages(root, final):
    """Never delete another bot or operation's staging or any published set."""
    prefix = '.incoming-' + final.name + '-'
    parent = os.open(root, DIR)
    try:
        device = os.fstat(parent).st_dev
        names = [name for name in os.listdir(parent) if name.startswith(prefix)]
        if len(names) > 512 or any(not TOKEN.fullmatch(name[len(prefix):]) for name in names):
            raise ValueError('invalid recovery staging directory name')
        for name in names:
            stage = open_directory(parent, name, device)
            try:
                entries = os.listdir(stage)
                if entries not in ([], ['tree']):
                    raise ValueError('unexpected recovery staging directory entry')
                if entries:
                    remove_tree(stage, device)
            finally:
                os.close(stage)
            os.rmdir(name, dir_fd=parent)
        os.fsync(parent)
    finally:
        os.close(parent)
