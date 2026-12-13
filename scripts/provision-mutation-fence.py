#!/usr/bin/env python3
"""Provision bot-scoped mutation lock files for isolated pilot rehearsals."""
import argparse
import grp
import os
from pathlib import Path
import stat

import t4panel_mutation_fence_seal as seal


from t4panel_scheduler_roster import enrolled_bots
ROOT = Path("/var/lib/t4panel-mutation-fences")


def provision(bot, root=ROOT, group="t4panel-agent", *, sealed=False):
    if os.geteuid() != 0 or bot not in enrolled_bots():
        raise ValueError("mutation fence provisioning requires an approved test bot and root")
    gid = grp.getgrnam(group).gr_gid
    root = Path(root)
    if not root.is_absolute() or os.path.realpath(root) != str(root):
        raise ValueError("unsafe mutation fence path")
    try:
        os.mkdir(root, 0o750)
        os.chown(root, 0, gid)
        os.chmod(root, 0o750)
    except FileExistsError:
        pass
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(directory)
        if (info.st_uid != 0 or info.st_gid != gid or stat.S_IMODE(info.st_mode) != 0o750):
            raise ValueError("unsafe mutation fence directory")
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        try:
            descriptor = os.open(f"{bot}.lock", flags | os.O_CREAT | os.O_EXCL, 0o600,
                                 dir_fd=directory)
            created = True
        except FileExistsError:
            descriptor = os.open(f"{bot}.lock", flags, dir_fd=directory)
            created = False
        try:
            if created:
                os.fchown(descriptor, 0, gid)
                os.fchmod(descriptor, 0o640)
                os.fsync(descriptor)
                os.fsync(directory)
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != gid
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o640):
                raise ValueError("unsafe mutation fence lock")
            if sealed:
                if created:
                    seal.create(directory, bot, info, gid)
                    os.fsync(directory)
                seal.verify(directory, bot, info)
        finally:
            os.close(descriptor)
    finally:
        os.close(directory)
    return {"botId": bot, "created": created}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bot_id", choices=sorted(enrolled_bots()))
    parser.add_argument("--sealed", action="store_true", help="require a protected lock identity")
    args = parser.parse_args()
    print(provision(args.bot_id, sealed=args.sealed))
