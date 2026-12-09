#!/usr/bin/env python3
"""Capture ownership and xattrs without applying source identities on restore."""
import base64
import os
import stat

import t4panel_backup_metadata_validate as limits
import t4panel_backup_paths as paths


def signature(info):
    return (info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


def xattrs(target, budget, *, link=False):
    names = os.listxattr(target, follow_symlinks=False) if link else os.listxattr(target)
    names = sorted((os.fsencode(name), name) for name in names)
    if len(names) > limits.MAX_ATTRIBUTES:
        raise ValueError('too many backup extended attributes')
    result = []
    for raw, name in names:
        value = (os.getxattr(target, name, follow_symlinks=False) if link else os.getxattr(target, name))
        if not raw or len(raw) > limits.MAX_NAME or len(value) > limits.MAX_VALUE:
            raise ValueError('backup extended attribute is too large')
        budget[0] += len(raw) + len(value)
        if budget[0] > limits.MAX_TOTAL:
            raise ValueError('backup extended attributes exceed the size limit')
        result.append([base64.b64encode(raw).decode('ascii'), base64.b64encode(value).decode('ascii')])
    return result


def record(info, attrs, path=None):
    result = {'uid': info.st_uid, 'gid': info.st_gid, 'mode': stat.S_IMODE(info.st_mode),
              'mtimeNs': info.st_mtime_ns, 'xattrs': attrs}
    if path is not None:
        result['path'] = path
    return result


def file_metadata(root, item, mount, budget):
    parent, name = paths.open_parent(root, item['path'], expected_mount=mount)
    try:
        before = os.stat(name, dir_fd=parent, follow_symlinks=False)
        flags = os.O_NOFOLLOW | os.O_CLOEXEC
        link = stat.S_ISLNK(before.st_mode)
        if link:
            fd = os.open(name, os.O_PATH | flags, dir_fd=parent)
        else:
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | flags
                         | (os.O_DIRECTORY if stat.S_ISDIR(before.st_mode) else 0), dir_fd=parent)
        try:
            paths.require_mount(fd, mount)
            if signature(os.fstat(fd)) != signature(before):
                raise ValueError('backup metadata changed while opening')
            target = f'/proc/self/fd/{parent}/{name}' if link else fd
            attrs = xattrs(target, budget, link=link)
            after = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if signature(before) != signature(after) or signature(before) != signature(os.fstat(fd)):
                raise ValueError('backup metadata changed while reading')
            kind = ('link' if link else 'dir' if stat.S_ISDIR(before.st_mode)
                    else 'file' if stat.S_ISREG(before.st_mode) else 'unsupported')
            if (kind != item['type'] or stat.S_IMODE(before.st_mode) & 0o777 != item['mode']
                    or before.st_mtime_ns != item['mtimeNs']):
                raise ValueError('backup metadata does not match the worktree')
            return record(before, attrs, item['path'])
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def capture(root, entries):
    descriptor = paths.open_root(root)
    try:
        mount = paths.mount_id(descriptor)
        before = os.fstat(descriptor)
        budget = [0]
        root_record = record(before, xattrs(descriptor, budget))
        items = [file_metadata(descriptor, item, mount, budget) for item in entries]
        if signature(before) != signature(os.fstat(descriptor)):
            raise ValueError('backup root metadata changed while reading')
        value = {'root': root_record, 'entries': items}
        limits.validate(value, entries)
        return value
    finally:
        os.close(descriptor)
