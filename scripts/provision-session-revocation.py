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
import time

from t4panel_scheduler_roster import enrolled_bots, BOT_ID

SEAL_CONTENT = b't4-session-seal-v1\n'


def checked_bot(bot):
    if not isinstance(bot, str) or bot not in enrolled_bots() or not BOT_ID.fullmatch(bot):
        raise ValueError('session enrollment is limited to the two approved test bots')


def private_root(path):
    info = path.lstat()
    if (not path.is_absolute() or os.path.realpath(path) != str(path) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError('unsafe session enrollment seal directory')
    for parent in path.parents:
        info = parent.lstat()
        sticky = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
                or (info.st_mode & 0o022 and not sticky)):
            raise ValueError('unsafe session enrollment directory ancestor')
    return path


def inspect(directory, name, uid):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 42):
            raise ValueError('unsafe session revocation state')
        return os.read(fd, 43)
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


def provision(root, bot, uid, gid, *, seals):
    checked_bot(bot)
    root = Path(root)
    seals = private_root(Path(seals))
    if seals == root or seals in root.parents or root in seals.parents:
        raise ValueError('session enrollment seals must use a separate protected directory')
    info = root.lstat()
    if (not root.is_absolute() or os.path.realpath(root) != str(root) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != uid or info.st_gid != gid or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError('unsafe session revocation directory')
    seal_directory = os.open(seals, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(seal_directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (os.fstat(seal_directory).st_dev, os.fstat(seal_directory).st_ino) != (seals.stat().st_dev, seals.stat().st_ino):
            raise ValueError('session enrollment directory changed')
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            opened = os.fstat(directory)
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                raise ValueError('session revocation directory changed')
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return enroll(directory, seal_directory, bot, uid, gid)
        finally:
            os.close(directory)
    finally:
        os.close(seal_directory)


def enroll(directory, seals, bot, uid, gid):
    names = (bot + '.lock', bot + '.cutoff')
    seal = bot + '.seal'
    existing = [name in os.listdir(directory) for name in names]
    sealed = seal in os.listdir(seals)
    if not sealed and existing == [False, False]:
        create(seals, seal, 0, 0, SEAL_CONTENT)
        os.fsync(seals)
        create(directory, names[0], uid, gid, b'')
        now = int(time.time())
        if not 0 < now <= 18446744073709522815:
            raise ValueError('invalid session enrollment time')
        create(directory, names[1], uid, gid, f'0 {now}\n'.encode())
        os.fsync(directory)
    elif not sealed or existing != [True, True]:
        raise RuntimeError('session enrollment state requires inspection')
    if inspect(seals, seal, 0) != SEAL_CONTENT:
        raise ValueError('invalid session enrollment seal')
    lock, cutoff = (inspect(directory, name, uid) for name in names)
    if lock or not cutoff.endswith(b'\n'):
        raise ValueError('invalid session revocation state')
    fields = cutoff[:-1].split(b' ')
    if len(fields) != 2 or not all(field.isdigit() for field in fields):
        raise ValueError('invalid session revocation state')
    value, latest_issued = map(int, fields)
    if (cutoff != f'{value} {latest_issued}\n'.encode()
            or max(value, latest_issued) > 18446744073709522815):
        raise ValueError('invalid session revocation cutoff')
    return {'botId': bot, 'provisioned': True, 'cutoff': value}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bot_id')
    parser.add_argument('root', type=Path)
    parser.add_argument('--seals', type=Path, default=Path('/etc/t4panel-agent/session-revocation-seals'))
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('root is required')
    try:
        account = pwd.getpwnam('t4panel-agent')
        result = provision(args.root, args.bot_id, account.pw_uid, account.pw_gid, seals=args.seals)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception as error:
        print('session revocation provisioning failed: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
