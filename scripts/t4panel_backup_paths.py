#!/usr/bin/env python3
"""Open snapshot entries beneath a pinned directory without following links."""
import os
from pathlib import Path
import stat

import t4panel_backup_manifest as spec


DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def open_root(root):
    root = Path(os.path.abspath(root))
    if os.path.realpath(root) != str(root):
        raise ValueError("snapshot root must not contain symlinks")
    return os.open(root, DIR_FLAGS)


def open_parent(root_fd, path):
    parts = spec.safe_path(path).split("/")
    parent = os.dup(root_fd)
    try:
        for component in parts[:-1]:
            child = os.open(component, DIR_FLAGS, dir_fd=parent)
            os.close(parent)
            parent = child
        return parent, parts[-1]
    except BaseException:
        os.close(parent)
        raise


def metadata(root_fd, path):
    parent, name = open_parent(root_fd, path)
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        target = os.readlink(name, dir_fd=parent) if stat.S_ISLNK(info.st_mode) else None
        return info, target
    finally:
        os.close(parent)


def open_file(root_fd, path):
    parent, name = open_parent(root_fd, path)
    try:
        return os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                       dir_fd=parent)
    finally:
        os.close(parent)
