#!/usr/bin/env python3
"""Initialize a test bot's optional session-revocation files without resetting them."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import stat
import sys

from t4panel_lifecycle import checked_bot


def inspect(directory, name, uid):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 21):
            raise ValueError('unsafe session revocation state')
        return os.read(fd, 22)
    finally:
        os.close(fd)


def create(directory, name, uid, gid, value):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                 0o600, dir_fd=directory)
    try:
        os.fchown(fd, uid, gid)
        os.fchmod(fd, 0o600)
        if os.write(fd, value) != len(value):
            raise OSError('incomplete session revocation state')
        os.fsync(fd)
    finally:
        os.close(fd)


def provision(root, bot, uid, gid):
    checked_bot(bot)
    root = Path(root)
    info = root.lstat()
    if (not root.is_absolute() or os.path.realpath(root) != str(root) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != uid or info.st_gid != gid or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError('unsafe session revocation directory')
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        opened = os.fstat(directory)
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError('session revocation directory changed')
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        names = (bot + '.lock', bot + '.cutoff')
        existing = [name in os.listdir(directory) for name in names]
        if existing == [False, False]:
            create(directory, names[0], uid, gid, b'')
            create(directory, names[1], uid, gid, b'0\n')
            os.fsync(directory)
        elif existing != [True, True]:
            raise RuntimeError('partial session revocation state requires inspection')
        lock, cutoff = (inspect(directory, name, uid) for name in names)
        if lock or not cutoff.endswith(b'\n') or not cutoff[:-1].isdigit():
            raise ValueError('invalid session revocation state')
        value = int(cutoff)
        if cutoff != f'{value}\n'.encode() or value > 18446744073709522815:
            raise ValueError('invalid session revocation cutoff')
        return {'botId': bot, 'provisioned': True, 'cutoff': value}
    finally:
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bot_id')
    parser.add_argument('root', type=Path)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('root is required')
    try:
        account = pwd.getpwnam('t4panel-agent')
        print(json.dumps(provision(args.root, args.bot_id, account.pw_uid, account.pw_gid), separators=(',', ':')))
        return 0
    except Exception as error:
        print('session revocation provisioning failed: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
