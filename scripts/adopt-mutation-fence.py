#!/usr/bin/env python3
"""Seal an existing, independently identified pilot mutation lock."""
import argparse
import fcntl
import grp
import json
import os
from pathlib import Path
import stat
import sys

from t4panel_database_registry_writer import directory
import t4panel_mutation_fence_seal as seal

APPROVED = {"8863203143", "8973044179"}
ROOT = Path("/var/lib/t4panel-mutation-fences")


def checked_lock(parent, bot, lock, expected, group):
    info = os.fstat(lock)
    current = os.stat(bot + ".lock", dir_fd=parent, follow_symlinks=False)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != group
            or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o640
            or info.st_dev != os.fstat(parent).st_dev
            or (info.st_dev, info.st_ino) != expected
            or (current.st_dev, current.st_ino) != expected):
        raise ValueError("mutation fence lock identity or permissions changed")
    return info


def adopt(bot, device, inode, root=ROOT, group="t4panel-agent"):
    if (os.geteuid() != 0 or bot not in APPROVED or type(device) is not int
            or type(inode) is not int or device < 0 or inode <= 0):
        raise ValueError("an approved test bot and verified lock identity are required")
    gid = grp.getgrnam(group).gr_gid
    parent = directory(Path(root), 0)
    try:
        info = os.fstat(parent)
        if info.st_gid != gid or stat.S_IMODE(info.st_mode) != 0o750:
            raise ValueError("unsafe mutation fence directory")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        lock = os.open(bot + ".lock", flags, dir_fd=parent)
        try:
            expected = (device, inode)
            checked_lock(parent, bot, lock, expected, gid)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            info = checked_lock(parent, bot, lock, expected, gid)
            try:
                os.stat(bot + ".seal", dir_fd=parent, follow_symlinks=False)
                created = False
            except FileNotFoundError:
                seal.create(parent, bot, info, gid)
                created = True
            seal.verify(parent, bot, info)
            if os.stat(bot + ".seal", dir_fd=parent, follow_symlinks=False).st_gid != gid:
                raise ValueError("unsafe mutation fence seal group")
            checked_lock(parent, bot, lock, expected, gid)
            os.fsync(parent)
            return {"botId": bot, "created": created}
        finally:
            os.close(lock)
    finally:
        os.close(parent)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bot_id", choices=sorted(APPROVED))
    parser.add_argument("--expected-device", type=int, required=True)
    parser.add_argument("--expected-inode", type=int, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(adopt(args.bot_id, args.expected_device, args.expected_inode)))
        return 0
    except Exception:
        print("mutation fence adoption failed; inspect state before retrying", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
