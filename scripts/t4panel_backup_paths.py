#!/usr/bin/env python3
"""Open snapshot entries beneath a pinned directory without following links."""
import os
from pathlib import Path
import stat

import t4panel_backup_manifest as spec


DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def mount_id(descriptor):
    # Linux fdinfo identifies the mount, including bind mounts on the same device.
    with open(f'/proc/self/fdinfo/{descriptor}', 'rb') as source:
        fields = [line.split(b':', 1)[1].strip() for line in source.read(4096).splitlines()
                  if line.startswith(b'mnt_id:')]
    if len(fields) != 1 or not fields[0].isdigit() or int(fields[0]) <= 0:
        raise ValueError('cannot verify snapshot mount identity')
    return int(fields[0])


def require_mount(descriptor, expected):
    if mount_id(descriptor) != expected:
        raise ValueError('snapshot crosses a mount boundary')


def open_root(root):
    root = Path(os.path.abspath(root))
    if os.path.realpath(root) != str(root):
        raise ValueError("snapshot root must not contain symlinks")
    return os.open(root, DIR_FLAGS)


def open_parent(root_fd, path, *, expected_mount=None):
    parts = spec.safe_path(path).split("/")
    expected_mount = mount_id(root_fd) if expected_mount is None else expected_mount
    parent = os.dup(root_fd)
    try:
        for component in parts[:-1]:
            child = os.open(component, DIR_FLAGS, dir_fd=parent)
            try:
                require_mount(child, expected_mount)
            except BaseException:
                os.close(child)
                raise
            os.close(parent)
            parent = child
        return parent, parts[-1]
    except BaseException:
        os.close(parent)
        raise


def metadata(root_fd, path, *, expected_mount=None):
    expected_mount = mount_id(root_fd) if expected_mount is None else expected_mount
    parent, name = open_parent(root_fd, path, expected_mount=expected_mount)
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        descriptor = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
        try:
            actual = os.fstat(descriptor)
            if (actual.st_dev, actual.st_ino) != (info.st_dev, info.st_ino):
                raise ValueError('snapshot entry changed while checking mount identity')
            require_mount(descriptor, expected_mount)
        finally:
            os.close(descriptor)
        target = os.readlink(name, dir_fd=parent) if stat.S_ISLNK(info.st_mode) else None
        return info, target
    finally:
        os.close(parent)


def open_file(root_fd, path, *, expected_mount=None):
    expected_mount = mount_id(root_fd) if expected_mount is None else expected_mount
    parent, name = open_parent(root_fd, path, expected_mount=expected_mount)
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                             dir_fd=parent)
        try:
            require_mount(descriptor, expected_mount)
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise
    finally:
        os.close(parent)
