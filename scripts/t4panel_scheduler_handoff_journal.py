#!/usr/bin/env python3
"""Durable journal for the isolated legacy scheduler handoff candidate."""
import json
import os
from pathlib import Path
import stat
import tempfile

from t4panel_scheduler_owner import BOT_ID, open_root


PHASES = {"forward", "shared", "rollback", "legacy"}


def read(bot, root):
    if not BOT_ID.fullmatch(bot):
        raise ValueError("invalid bot ID")
    directory = open_root(root)
    try:
        try:
            descriptor = os.open(f"scheduler-handoff-{bot}.json", os.O_RDONLY | os.O_NOFOLLOW
                                 | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return None
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
                raise ValueError("unsafe scheduler handoff journal")
            data = json.loads(os.read(descriptor, 4097))
        finally:
            os.close(descriptor)
    finally:
        os.close(directory)
    if (not isinstance(data, dict)
            or set(data) != {"schema", "botId", "phase", "timerEnabled", "timerActive", "lockMode"}
            or type(data["schema"]) is not int or data["schema"] != 1
            or data["botId"] != bot or data["phase"] not in PHASES
            or type(data["timerEnabled"]) is not bool or type(data["timerActive"]) is not bool
            or data["lockMode"] not in (0o600, 0o644)):
        raise ValueError("invalid scheduler handoff journal")
    return data


def write(bot, data, root):
    if os.geteuid() != 0 or not BOT_ID.fullmatch(bot):
        raise PermissionError("scheduler handoff requires root")
    directory = open_root(root)
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=".scheduler-handoff.", dir=root)
        with os.fdopen(descriptor, "w") as output:
            os.fchmod(output.fileno(), 0o600)
            json.dump(data, output, separators=(",", ":"))
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, f"scheduler-handoff-{bot}.json", dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        if temporary is not None:
            try:
                Path(temporary).unlink()
            except FileNotFoundError:
                pass
        os.close(directory)
