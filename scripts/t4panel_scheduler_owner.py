#!/usr/bin/env python3
"""Read and atomically persist scheduler ownership for a bot."""
import json
import os
from pathlib import Path
import re
import stat
import tempfile


BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
ROOT = Path("/var/lib/t4panel-lifecycle")
OWNERS = {"legacy", "shared", "transition"}


def open_root(root):
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    info = os.fstat(descriptor)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
            or stat.S_IMODE(info.st_mode) != 0o755 or os.path.realpath(root) != str(root)):
        os.close(descriptor)
        raise ValueError("unsafe scheduler ownership directory")
    return descriptor


def owner_for(bot, root=ROOT):
    if not BOT_ID.fullmatch(bot):
        raise ValueError("invalid bot ID")
    try:
        directory = open_root(root)
    except FileNotFoundError:
        return None
    try:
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
                    or type(document["schema"]) is not int or document["schema"] != 1
                    or document["botId"] != bot
                    or document["owner"] not in OWNERS):
                raise ValueError("invalid scheduler ownership document")
            return document["owner"]
        finally:
            os.close(descriptor)
    finally:
        os.close(directory)


def write_owner(bot, owner, root=ROOT):
    """Write under the caller's bot-scoped control lock; never changes processes."""
    if os.geteuid() != 0 or not BOT_ID.fullmatch(bot) or owner not in OWNERS:
        raise ValueError("invalid scheduler ownership update")
    directory = open_root(root)
    temporary = None
    try:
        owner_for(bot, root)
        descriptor, temporary = tempfile.mkstemp(prefix=".scheduler-owner.", dir=root)
        try:
            os.fchmod(descriptor, 0o644)
            payload = {"schema": 1, "botId": bot, "owner": owner}
            with os.fdopen(descriptor, "w") as output:
                json.dump(payload, output, separators=(",", ":"))
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
        except BaseException:
            try:
                os.close(descriptor)
            except OSError:
                pass
            raise
        os.replace(temporary, f"scheduler-owner-{bot}.json", dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        os.close(directory)
