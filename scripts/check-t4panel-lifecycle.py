#!/usr/bin/env python3
"""Return 75 for a bot that must not execute under durable lifecycle state."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys


BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
ROOT = Path("/var/lib/t4panel-lifecycle")
STATES = {"starting", "running", "stopping", "stopped"}


def state_for(bot, root=ROOT):
    if not BOT_ID.fullmatch(bot):
        raise ValueError("invalid bot ID")
    try:
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    try:
        parent = os.fstat(directory)
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0
                or stat.S_IMODE(parent.st_mode) != 0o755):
            raise ValueError("unsafe lifecycle state directory")
        for suffix in ('.migration-intent', '.migration-fence'):
            try:
                os.stat(bot + suffix, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            return 'stopped'
        try:
            descriptor = os.open(f"{bot}.json", os.O_RDONLY | os.O_NOFOLLOW
                                 | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return None
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or info.st_mode & 0o022 or info.st_size > 4096):
                raise ValueError("unsafe lifecycle state file")
            with os.fdopen(descriptor, "rb", closefd=False) as source:
                document = json.loads(source.read(4097))
            if (not isinstance(document, dict)
                    or set(document) != {"schema", "botId", "state", "updatedAt"}
                    or document["schema"] != 1 or document["botId"] != bot
                    or document["state"] not in STATES
                    or not isinstance(document["updatedAt"], int)
                    or isinstance(document["updatedAt"], bool)
                    or document["updatedAt"] < 0):
                raise ValueError("invalid lifecycle state document")
            return document["state"]
        finally:
            os.close(descriptor)
    finally:
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bot_id")
    args = parser.parse_args()
    try:
        state = state_for(args.bot_id, Path(os.environ.get("T4PANEL_LIFECYCLE_STATE_ROOT", ROOT)))
    except Exception as error:
        print(f"t4panel lifecycle guard: {error}", file=sys.stderr)
        return 74
    return 0 if state in (None, "running") else 75


if __name__ == "__main__":
    raise SystemExit(main())
