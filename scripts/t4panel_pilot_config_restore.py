#!/usr/bin/env python3
"""Reconstruct a pilot config only in an empty root-only directory."""
import hashlib
import os
from pathlib import Path
import stat

from t4panel_database_registry_writer import directory
from t4panel_pilot_config_snapshot import attributes
from t4panel_pilot_snapshot_store import binary, validate
from t4panel_pilot_php_config import MAX_BYTES


def verify(fd, value):
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != value['uid']
            or info.st_gid != value['gid'] or stat.S_IMODE(info.st_mode) != value['mode']
            or info.st_size != value['source'][2] or info.st_mtime_ns != value['source'][3]):
        raise ValueError('reconstructed config metadata differs')
    os.lseek(fd, 0, os.SEEK_SET)
    with os.fdopen(fd, 'rb', closefd=False) as source:
        content = source.read(MAX_BYTES + 1)
    if hashlib.sha256(content).hexdigest() != value['sha256'] or attributes(fd) != value['attributes']:
        raise ValueError('reconstructed config content differs')


def materialize(root, value):
    if os.geteuid() != 0:
        raise PermissionError('config reconstruction requires root')
    validate(value)
    parent = directory(Path(root), 0)
    descriptor, created = None, None
    try:
        if stat.S_IMODE(os.fstat(parent).st_mode) != 0o700 or os.listdir(parent):
            raise ValueError('recovery directory is not empty and root-only')
        descriptor = os.open('config.php', os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                             0o600, dir_fd=parent)
        created = os.fstat(descriptor)
        content = binary(value['content'], MAX_BYTES)
        with os.fdopen(descriptor, 'wb', closefd=False) as target:
            target.write(content)
            target.flush()
        os.fchown(descriptor, value['uid'], value['gid'])
        os.fchmod(descriptor, value['mode'])
        for attribute in value['attributes']:
            os.setxattr(descriptor, binary(attribute['name'], 255), binary(attribute['value'], 128 * 1024))
        os.utime(descriptor, ns=(os.fstat(descriptor).st_atime_ns, value['source'][3]))
        os.fsync(descriptor)
        verify(descriptor, value)
        current = os.stat('config.php', dir_fd=parent, follow_symlinks=False)
        root_info, opened = Path(root).lstat(), os.fstat(parent)
        if ((current.st_dev, current.st_ino) != (created.st_dev, created.st_ino)
                or (root_info.st_dev, root_info.st_ino, root_info.st_uid, root_info.st_mode) !=
                   (opened.st_dev, opened.st_ino, opened.st_uid, opened.st_mode)):
            raise ValueError('reconstructed config changed')
        os.fsync(parent)
    except BaseException:
        if created is not None:
            try:
                current = os.stat('config.php', dir_fd=parent, follow_symlinks=False)
                if (current.st_dev, current.st_ino) == (created.st_dev, created.st_ino):
                    os.unlink('config.php', dir_fd=parent)
                    os.fsync(parent)
            except FileNotFoundError:
                pass
        raise
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(parent)
