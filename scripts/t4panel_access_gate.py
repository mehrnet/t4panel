#!/usr/bin/env python3
"""Manage a durable test-bot access fence for future zone handoffs."""
import argparse
import json
import os
from pathlib import Path
import stat
import sys

from t4panel_lifecycle import checked_bot
from t4panel_scheduler_control import CONTROL_ROOT, control_lock

ROOT = Path('/etc/t4panel-agent/access-gate')


def set_denied(bot, root, denied, *, owner=0):
    checked_bot(bot)
    if type(denied) is not bool:
        raise ValueError('invalid access fence state')
    root = Path(root)
    info = root.lstat()
    if (not root.is_absolute() or not stat.S_ISDIR(info.st_mode) or info.st_uid != owner
            or info.st_mode & 0o022 or os.path.realpath(root) != str(root)):
        raise ValueError('unsafe access fence directory')
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        actual = os.fstat(directory)
        if (actual.st_dev, actual.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError('access fence directory changed')
        name = bot + '.denied'
        if denied:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                         0o644, dir_fd=directory)
            try:
                os.fchmod(fd, 0o644)
                os.fsync(fd)
            finally:
                os.close(fd)
        else:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
            try:
                metadata = os.fstat(fd)
                if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != owner or metadata.st_nlink != 1
                        or stat.S_IMODE(metadata.st_mode) != 0o644 or metadata.st_size != 0):
                    raise ValueError('unsafe access fence marker')
            finally:
                os.close(fd)
            os.unlink(name, dir_fd=directory)
        os.fsync(directory)
    finally:
        os.close(directory)


def change(bot, root, denied, *, control_root=CONTROL_ROOT, owner=0):
    checked_bot(bot)
    control_root = Path(control_root)
    with control_lock(bot, root=control_root, owner=owner):
        if not denied and any(os.path.lexists(control_root / (bot + suffix))
                              for suffix in ('.migration-intent', '.migration-fence')):
            raise RuntimeError('migration still owns the access fence')
        set_denied(bot, root, denied, owner=owner)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('deny', 'allow'))
    parser.add_argument('bot_id')
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('access fence management requires root')
    try:
        change(args.bot_id, ROOT, args.action == 'deny')
        print(json.dumps({'botId': args.bot_id, 'denied': args.action == 'deny'}, separators=(',', ':')))
        return 0
    except Exception:
        print('access fence change failed; inspect existing state before retrying', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
