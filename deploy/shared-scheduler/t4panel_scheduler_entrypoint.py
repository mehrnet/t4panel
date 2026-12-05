#!/usr/bin/env python3
"""Read and validate a root-owned, bot-scoped PHP scheduler entrypoint."""
import json
import os
from pathlib import Path
import re
import stat


CONFIG_ROOT = Path("/etc/t4panel-scheduler/entrypoints")
BOT = re.compile(r"[1-9][0-9]{0,19}\Z", re.ASCII)
PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}\Z", re.ASCII)
MAX_BYTES = 4096


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate scheduler entrypoint field")
        result[key] = value
    return result


def trusted_directory(path):
    info = path.lstat()
    if (not path.is_absolute() or os.path.realpath(path) != str(path)
            or not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022):
        raise ValueError("unsafe scheduler entrypoint directory")


def read(bot, root=CONFIG_ROOT):
    if not isinstance(bot, str) or BOT.fullmatch(bot) is None:
        raise ValueError("invalid scheduler bot ID")
    root = Path(root)
    trusted_directory(root.parent)
    trusted_directory(root)
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        descriptor = os.open(f"{bot}.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
                             | os.O_NONBLOCK, dir_fd=directory)
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or info.st_mode & 0o022 or info.st_size > MAX_BYTES):
                raise ValueError("unsafe scheduler entrypoint file")
            raw = os.read(descriptor, MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("scheduler entrypoint file exceeds its size limit")
            data = json.loads(raw, object_pairs_hook=unique_fields)
        finally:
            os.close(descriptor)
    finally:
        os.close(directory)
    if (not isinstance(data, dict) or set(data) != {"schema", "botId", "path"}
            or type(data["schema"]) is not int or data["schema"] != 1
            or data["botId"] != bot or not isinstance(data["path"], str)
            or len(data["path"]) > 512 or not data["path"].endswith(".php")):
        raise ValueError("invalid scheduler entrypoint document")
    parts = data["path"].split("/")
    if len(parts) > 16 or any(PART.fullmatch(part) is None for part in parts):
        raise ValueError("invalid scheduler entrypoint path")
    return parts


def resolve(tree, parts, uid, gid):
    """Reject symlinks, mount crossings, hard links and other tenants' files."""
    current = Path(tree)
    device = current.lstat().st_dev
    for part in parts[:-1]:
        current /= part
        info = current.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_gid != gid
                or info.st_dev != device or info.st_mode & 0o007):
            raise ValueError("unsafe scheduler entrypoint directory")
    current /= parts[-1]
    info = current.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_gid != gid
            or info.st_dev != device or info.st_nlink != 1 or info.st_mode & 0o002):
        raise ValueError("tenant cron entrypoint is missing or unsafe")
    return current
