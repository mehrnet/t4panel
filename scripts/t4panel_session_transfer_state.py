#!/usr/bin/env python3
"""Transfer enrolled session state while the caller maintains bot access fences."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import secrets
import stat

from t4panel_backup_paths import mount_id
from t4panel_lifecycle import checked_bot
import t4panel_session_transfer_format as wire

DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK


def directory(path, owner, mode):
    path = Path(path)
    info = path.lstat()
    if (not path.is_absolute() or os.path.realpath(path) != str(path) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != owner or (mode is not None and stat.S_IMODE(info.st_mode) != mode)
            or info.st_mode & 0o022):
        raise ValueError('unsafe session transfer directory')
    for parent in path.parents:
        item = parent.lstat()
        sticky = item.st_uid == 0 and bool(item.st_mode & stat.S_ISVTX)
        if (not stat.S_ISDIR(item.st_mode) or item.st_uid != 0
                or (item.st_mode & 0o022 and not sticky)):
            raise ValueError('unsafe session transfer ancestor')
    fd = os.open(path, DIR)
    opened = os.fstat(fd)
    if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
        os.close(fd)
        raise ValueError('session transfer directory changed')
    return fd


def open_file(parent, name, owner, mode, limit, flags=FILE, group=None):
    fd = os.open(name, flags, dir_fd=parent)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or (group is not None and info.st_gid != group)
                or stat.S_IMODE(info.st_mode) != mode or info.st_size > limit
                or mount_id(fd) != mount_id(parent)):
            raise ValueError('unsafe session transfer file')
        return fd
    except BaseException:
        os.close(fd)
        raise


def verify_gate(path, bot):
    gate = directory(path, 0, None)
    try:
        marker = open_file(gate, bot + '.denied', 0, 0o644, 0)
        os.close(marker)
    finally:
        os.close(gate)


def verify_seal(path, bot):
    seals = directory(path, 0, 0o700)
    try:
        fd = open_file(seals, bot + '.seal', 0, 0o600, 21)
        try:
            if os.read(fd, 22) != b't4-session-seal-v1\n':
                raise ValueError('invalid session enrollment seal')
        finally:
            os.close(fd)
    finally:
        os.close(seals)


def state(parent, bot, owner):
    fd = open_file(parent, bot + '.cutoff', owner, 0o600, 42, group=os.fstat(parent).st_gid)
    try:
        before = os.fstat(fd)
        raw = os.read(fd, 43)
        after = os.fstat(fd)
        current = os.stat(bot + '.cutoff', dir_fd=parent, follow_symlinks=False)
        stamp = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
        if len(raw) != before.st_size or stamp(before) != stamp(after) or stamp(before) != stamp(current):
            raise ValueError('session transfer state changed while reading')
        fields = raw.rstrip(b'\n').split(b' ')
        if (len(fields) != 2 or not all(item.isdigit() for item in fields)
                or raw != b' '.join(fields) + b'\n'):
            raise ValueError('invalid session transfer state')
        cutoff, latest = map(int, fields)
        if raw != f'{cutoff} {latest}\n'.encode() or max(cutoff, latest) > wire.MAX_TIME:
            raise ValueError('invalid session transfer state')
        return cutoff, latest
    finally:
        os.close(fd)


@contextmanager
def locked(root, seals, gate, bot, owner):
    checked_bot(bot)
    if os.geteuid() != 0 or type(owner) is not int or owner <= 0:
        raise ValueError('session transfer requires root and an unprivileged agent')
    paths = [Path(root), Path(seals), Path(gate)]
    if any(first == second or first in second.parents or second in first.parents
           for index, first in enumerate(paths) for second in paths[index + 1:]):
        raise ValueError('session state, seals and access gate must be separate')
    verify_gate(gate, bot)
    verify_seal(seals, bot)
    parent = directory(root, owner, 0o700)
    lock = None
    try:
        lock = open_file(parent, bot + '.lock', owner, 0o600, 0,
                         os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, os.fstat(parent).st_gid)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        verify_gate(gate, bot)
        verify_seal(seals, bot)
        yield parent
        current = os.stat(bot + '.lock', dir_fd=parent, follow_symlinks=False)
        held = os.fstat(lock)
        named = Path(root).lstat()
        opened = os.fstat(parent)
        if (current.st_dev, current.st_ino) != (held.st_dev, held.st_ino) or (
                named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino):
            raise ValueError('session transfer lock or directory changed')
        verify_gate(gate, bot)
        verify_seal(seals, bot)
    finally:
        if lock is not None:
            os.close(lock)
        os.close(parent)


def publish(parent, bot, owner, group, cutoff, latest):
    name = '.session-import-' + secrets.token_hex(16)
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                 0o600, dir_fd=parent)
    try:
        os.fchown(fd, owner, group)
        os.fchmod(fd, 0o600)
        content = f'{cutoff} {latest}\n'.encode()
        if os.write(fd, content) != len(content):
            raise OSError('incomplete session transfer state')
        os.fsync(fd)
        os.replace(name, bot + '.cutoff', src_dir_fd=parent, dst_dir_fd=parent)
        os.fsync(parent)
    finally:
        os.close(fd)
        try:
            os.unlink(name, dir_fd=parent)
        except FileNotFoundError:
            pass


def sync_state(parent, bot, owner):
    fd = open_file(parent, bot + '.cutoff', owner, 0o600, 42, group=os.fstat(parent).st_gid)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    os.fsync(parent)


def export_state(root, seals, gate, owner, bot, source, target, epoch, operation, key):
    with locked(root, seals, gate, bot, owner) as parent:
        cutoff, latest = state(parent, bot, owner)
        sync_state(parent, bot, owner)
        if state(parent, bot, owner) != (cutoff, latest):
            raise RuntimeError('session state changed during capture')
        return wire.encoded(wire.build(bot, source, target, epoch, operation, key, cutoff, latest))


def merge_state(root, seals, gate, owner, group, bot, source, target, epoch, operation, key, raw):
    value = wire.validate(raw, bot, source, target, epoch, operation, key)
    if type(group) is not int or group <= 0:
        raise ValueError('invalid session transfer group')
    with locked(root, seals, gate, bot, owner) as parent:
        if os.fstat(parent).st_gid != group:
            raise ValueError('session state group does not match the agent')
        before = state(parent, bot, owner)
        after = (max(before[0], value['cutoff']), max(before[1], value['latestIssued']))
        if after != before:
            publish(parent, bot, owner, group, *after)
        else:
            sync_state(parent, bot, owner)
        return {'botId': bot, 'cutoff': after[0], 'latestIssued': after[1], 'changed': after != before}
