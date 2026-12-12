#!/usr/bin/env python3
"""Enroll one test bot's nonrenewable legacy-session transition window."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import sys
import time

from t4panel_access_epoch import _read as read_epoch
from t4panel_lifecycle import checked_bot
from t4panel_scheduler_control import control_lock
from t4panel_session_transfer_state import directory, open_file, state, verify_seal

LIFETIME = 8 * 3600


def create(parent, name, content, mode):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                 mode, dir_fd=parent)
    try:
        os.fchmod(fd, mode)
        if os.write(fd, content) != len(content):
            raise OSError('incomplete epoch transition state')
        os.fsync(fd)
    finally:
        os.close(fd)
    os.fsync(parent)


def inspect(parent, name, mode):
    fd = open_file(parent, name, 0, mode, 42, group=0)
    try:
        info = os.fstat(fd)
        value = os.read(fd, 43)
        after = os.fstat(fd)
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        stamp = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        if len(value) != info.st_size or stamp(info) != stamp(after) or stamp(info) != stamp(current):
            raise ValueError('epoch transition state changed')
        return value
    finally:
        os.close(fd)


def record(epoch_dir, seals, bot, epoch, now):
    marker, seal = bot + '.legacy', bot + '.legacy.seal'
    present, sealed = marker in os.listdir(epoch_dir), seal in os.listdir(seals)
    if not present and not sealed:
        content = f'{epoch} {now + LIFETIME}\n'.encode('ascii')
        create(seals, seal, content, 0o600)
        create(epoch_dir, marker, content, 0o644)
    elif present != sealed:
        raise RuntimeError('epoch transition enrollment requires inspection')
    content = inspect(epoch_dir, marker, 0o644)
    if content != inspect(seals, seal, 0o600):
        raise ValueError('epoch transition enrollment does not match its seal')
    fields = content.rstrip(b'\n').split(b' ')
    if len(fields) != 2 or not all(item.isdigit() for item in fields):
        raise ValueError('invalid epoch transition enrollment')
    recorded, until = map(int, fields)
    if (content != f'{recorded} {until}\n'.encode('ascii') or recorded != epoch
            or until > now + LIFETIME or until <= 0):
        raise ValueError('stale or invalid epoch transition enrollment')
    return {'botId': bot, 'epoch': epoch, 'until': until, 'active': now < until}


def provision(bot, epoch_root, transition_seals, revocation_root, revocation_seals, gate_root,
              control_root, uid, gid, *, clock=time.time):
    checked_bot(bot)
    if os.geteuid() != 0 or type(uid) is not int or type(gid) is not int or min(uid, gid) <= 0:
        raise ValueError('epoch transition requires root and an unprivileged agent')
    paths = [Path(path) for path in (epoch_root, transition_seals, revocation_root,
                                    revocation_seals, gate_root, control_root)]
    if any(first == second or first in second.parents or second in first.parents
           for index, first in enumerate(paths) for second in paths[index + 1:]):
        raise ValueError('epoch transition directories must be separate')
    now = int(clock())
    if now <= 0 or now + LIFETIME > 9_007_199_254_740_991:
        raise ValueError('invalid epoch transition clock')
    with control_lock(bot, root=paths[5]):
        descriptors = []
        try:
            for path, owner, mode in ((paths[0], 0, None), (paths[1], 0, 0o700),
                                      (paths[2], uid, 0o700), (paths[4], 0, None)):
                descriptors.append(directory(path, owner, mode))
            epochs, seals, revocations, _gate = descriptors
            verify_seal(paths[3], bot)
            epoch_lock = open_file(epochs, bot + '.lock', 0, 0o600, 0, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
            descriptors.append(epoch_lock)
            fcntl.flock(epoch_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            session_lock = open_file(revocations, bot + '.lock', uid, 0o600, 0,
                                     os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, gid)
            descriptors.append(session_lock)
            fcntl.flock(session_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            epoch = read_epoch(paths[0] / (bot + '.epoch'), 0)
            if epoch is None or os.fstat(revocations).st_gid != gid:
                raise ValueError('epoch or session enrollment is missing')
            state(revocations, bot, uid)
            return record(epochs, seals, bot, epoch, now)
        finally:
            for fd in reversed(descriptors):
                os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bot_id')
    for name in ('epoch-root', 'transition-seals', 'revocation-root', 'revocation-seals', 'gate-root', 'control-root'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--agent-user', default='t4panel-agent')
    args = parser.parse_args()
    try:
        account = pwd.getpwnam(args.agent_user)
        result = provision(args.bot_id, args.epoch_root, args.transition_seals, args.revocation_root,
                           args.revocation_seals, args.gate_root, args.control_root, account.pw_uid, account.pw_gid)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception as error:
        print('epoch transition enrollment failed: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
