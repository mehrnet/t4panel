#!/usr/bin/env python3
"""Fence cron execution according to the durable scheduler owner."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys


BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
ROOT = Path("/var/lib/t4panel-lifecycle")
OWNERS = {"legacy", "shared", "transition"}


def owner_for(bot, root=ROOT):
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
            raise ValueError("unsafe scheduler ownership directory")
        try:
            descriptor = os.open(f"scheduler-owner-{bot}.json", os.O_RDONLY | os.O_NOFOLLOW
                                 | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return None
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or info.st_mode & 0o022 or info.st_size > 4096):
                raise ValueError("unsafe scheduler ownership file")
            document = json.loads(os.read(descriptor, 4097))
            if (not isinstance(document, dict)
                    or set(document) != {"schema", "botId", "owner"}
                    or document["schema"] != 1 or document["botId"] != bot
                    or document["owner"] not in OWNERS):
                raise ValueError("invalid scheduler ownership document")
            return document["owner"]
        finally:
            os.close(descriptor)
    finally:
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bot_id")
    parser.add_argument("owner", choices=("legacy", "shared"))
    args = parser.parse_args()
    try:
        root = Path(os.environ.get("T4PANEL_LIFECYCLE_STATE_ROOT", ROOT))
        owner = owner_for(args.bot_id, root)
    except Exception as error:
        print(f"t4panel scheduler ownership guard: {error}", file=sys.stderr)
        return 74
    return 0 if owner is None or owner == args.owner else 75


if __name__ == "__main__":
    raise SystemExit(main())
