#!/usr/bin/env python3
"""Explicitly create a new empty registry; never replace existing state."""
import argparse
import grp
import json
import os
from pathlib import Path
import sys

from t4panel_database_registry_writer import REGISTRY, directory


def create_file(parent, name, content, group, mode):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(name, flags, 0o600, dir_fd=parent)
    try:
        os.fchown(fd, 0, group)
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb", closefd=False) as target:
            target.write(content)
            target.flush()
            os.fsync(fd)
        return os.fstat(fd)
    finally:
        os.close(fd)


def provision(path, group):
    if os.geteuid() != 0 or not isinstance(group, int) or group < 0:
        raise ValueError("database registry provisioning requires root and a valid group")
    path = Path(path)
    if not path.is_absolute() or path.name in ("", ".", ".."):
        raise ValueError("invalid database registry directory")
    parent = directory(path.parent, 0)
    try:
        os.mkdir(path.name, 0o700, dir_fd=parent)
        child = os.open(path.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                        dir_fd=parent)
        try:
            os.fchown(child, 0, group)
            os.fchmod(child, 0o750)
            lock = create_file(child, ".databases.lock", b"", 0, 0o600)
            identity = {"schema": 1, "device": lock.st_dev, "inode": lock.st_ino}
            create_file(child, ".databases.lock-identity", json.dumps(identity).encode(), 0, 0o600)
            create_file(child, "databases.json", b'{"schema":1,"bindings":[]}\n', group, 0o640)
            os.fsync(child)
        finally:
            os.close(child)
        os.fsync(parent)
    finally:
        os.close(parent)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", default="t4panel-agent", help="existing agent group")
    args = parser.parse_args()
    try:
        provision(REGISTRY.parent, grp.getgrnam(args.group).gr_gid)
        print("empty database registry created; configure the agent separately")
        return 0
    except Exception:
        print("database registry provisioning failed; inspect existing state before retrying", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
