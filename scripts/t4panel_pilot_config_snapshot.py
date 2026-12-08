#!/usr/bin/env python3
"""Capture one pilot config and its metadata without executing PHP."""
import base64
import hashlib
import os
import stat

from t4panel_database_registry_writer import directory
from t4panel_pilot_php_config import BOT, MAX_BYTES, open_config

MAX_ATTRIBUTES = 64
MAX_ATTRIBUTE_BYTES = 128 * 1024


def encode(value):
    return base64.b64encode(value).decode('ascii')


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def attributes(fd):
    names = sorted(os.fsencode(name) for name in os.listxattr(fd))
    if len(names) > MAX_ATTRIBUTES or len(set(names)) != len(names):
        raise ValueError('too many config attributes')
    result, total = [], 0
    for name in names:
        if not name or len(name) > 255 or b'\0' in name:
            raise ValueError('invalid config attribute')
        value = os.getxattr(fd, name)
        total += len(name) + len(value)
        if total > MAX_ATTRIBUTE_BYTES:
            raise ValueError('config attributes are too large')
        result.append({'name': encode(name), 'value': encode(value)})
    return result


def capture(root, owner, expected):
    content, tree_identity, source = open_config(root, owner)
    if (hashlib.sha256(content).hexdigest(), tree_identity, source) != (
            expected['sha256'], expected['tree'], expected['stamp']):
        raise ValueError('pilot config changed before capture')
    base = directory(root, 0)
    try:
        tree = os.open(BOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=base)
        try:
            info = os.fstat(tree)
            if (info.st_dev, info.st_ino) != tree_identity:
                raise ValueError('pilot tree changed')
            descriptor = os.open('config.php', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                                 dir_fd=tree)
            try:
                before = os.fstat(descriptor)
                if (stamp(before) != source or before.st_uid != owner or before.st_nlink != 1
                        or not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_BYTES):
                    raise ValueError('pilot config changed before metadata capture')
                found = attributes(descriptor)
                current = os.stat('config.php', dir_fd=tree, follow_symlinks=False)
                live_tree = os.stat(BOT, dir_fd=base, follow_symlinks=False)
                if (stamp(os.fstat(descriptor)) != source or stamp(current) != source
                        or (live_tree.st_dev, live_tree.st_ino) != tree_identity):
                    raise ValueError('pilot config changed during capture')
                return {'schema': 1, 'botId': BOT, 'tree': list(tree_identity), 'source': list(source),
                        'uid': before.st_uid, 'gid': before.st_gid, 'mode': stat.S_IMODE(before.st_mode),
                        'content': encode(content), 'sha256': expected['sha256'], 'attributes': found}
            finally:
                os.close(descriptor)
        finally:
            os.close(tree)
    finally:
        os.close(base)
