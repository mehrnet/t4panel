#!/usr/bin/env python3
"""Recreate volatile tenant runtime directories before shared services start."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from t4panel_lifecycle import Manager, Readiness

VERSIONS = frozenset(("7.4", "8.1", "8.2", "8.3", "8.4", "8.5", "8.6"))
BOT = re.compile(r"[1-9][0-9]{0,19}\Z", re.ASCII)
POOL_ROOT = Path("/etc/t4panel/php-fpm")
PROVISION = Path("/usr/local/libexec/t4panel/provision-fpm-runtime.py")


def directory(path, owner):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022
            or os.path.realpath(path) != str(path)):
        raise ValueError("unsafe PHP pool directory")


def inventory(root=POOL_ROOT, owner=0):
    """Return unique bot IDs from protected, explicitly installed pool files."""
    root = Path(root)
    try:
        directory(root, owner)
    except FileNotFoundError:
        return []
    found = set()
    for version in sorted(VERSIONS):
        parent = root / version
        try:
            directory(parent, owner)
        except FileNotFoundError:
            continue
        pools = parent / "pools"
        directory(pools, owner)
        for path in pools.iterdir():
            if not path.name.endswith(".conf") or not BOT.fullmatch(path.name[:-5]):
                raise ValueError("unexpected PHP pool entry")
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                    or info.st_mode & 0o022 or not 0 < info.st_size <= 65536):
                raise ValueError("unsafe PHP pool entry")
            bot = path.name[:-5]
            if bot in found:
                raise ValueError("bot is assigned to multiple PHP versions")
            found.add(bot)
    return sorted(found)


def restore(root, provision, manager, owner=0):
    bots = inventory(root, owner)
    for bot in bots:
        provision(bot)
        try:
            state = manager._read_state(bot)
        except Exception:
            manager._ensure_marker(bot)
            raise
        if state != "running":
            manager._ensure_marker(bot)
    return bots


def provision(bot):
    result = subprocess.run([sys.executable, str(PROVISION), bot], capture_output=True,
                            timeout=30, check=False)
    if result.returncode:
        raise RuntimeError("could not restore tenant runtime")


def main():
    if os.geteuid() != 0:
        raise SystemExit("runtime restoration requires root")
    try:
        bots = restore(POOL_ROOT, provision, Manager(Readiness(None, None)))
        print(json.dumps({"restored": len(bots)}, separators=(",", ":")))
    except Exception:
        print("runtime restoration failed; inspect pool and lifecycle state", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
