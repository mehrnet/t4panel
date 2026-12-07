#!/usr/bin/env python3
"""Update a protected database registry for one approved pilot bot."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import secrets
import stat
import sys

from t4panel_database_registry_validate import MAX_BYTES, binding, document
from t4panel_lifecycle import checked_bot
from t4panel_source_fence import _mutation
from t4panel_mutation_fence_seal import verify as verify_bot_seal
from t4panel_webhook_config import unique_fields

REGISTRY = Path("/etc/t4panel-agent/database-registry/databases.json")
FENCES = Path("/var/lib/t4panel-mutation-fences")


def directory(path, owner):
    path = Path(path)
    if not path.is_absolute() or os.path.realpath(path) != str(path):
        raise ValueError("unsafe database registry directory")
    for ancestor in (path, *path.parents):
        info = ancestor.lstat()
        sticky_root = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, owner)
                or (info.st_mode & 0o022 and not sticky_root)):
            raise ValueError("unsafe database registry directory")
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    info, current = os.fstat(fd), path.lstat()
    if (info.st_uid != owner or info.st_mode & 0o022
            or (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino)):
        os.close(fd)
        raise ValueError("unsafe database registry directory")
    return fd


def open_file(directory_fd, name, owner, mode):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory_fd)
    info = os.fstat(fd)
    parent = os.fstat(directory_fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != mode or info.st_dev != parent.st_dev):
        os.close(fd)
        raise ValueError("unsafe database registry file")
    return fd, info


def read_registry(directory_fd, name, owner):
    fd, before = open_file(directory_fd, name, owner, 0o640)
    try:
        if not 0 < before.st_size <= MAX_BYTES:
            raise ValueError("invalid database registry size")
        with os.fdopen(fd, "rb", closefd=False) as source:
            content = source.read(MAX_BYTES + 1)
        after = os.fstat(fd)
        current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if (len(content) != before.st_size or before.st_mtime_ns != after.st_mtime_ns
                or before.st_ctime_ns != after.st_ctime_ns or before.st_size != after.st_size
                or (before.st_dev, before.st_ino) != (current.st_dev, current.st_ino)):
            raise ValueError("database registry changed while reading")
        return document(content), before.st_gid
    finally:
        os.close(fd)


def confirm_lock(directory_fd, lock_info, owner):
    fd, before = open_file(directory_fd, ".databases.lock-identity", owner, 0o600)
    try:
        content = os.read(fd, 513)
        after = os.fstat(fd)
        current = os.stat(".databases.lock-identity", dir_fd=directory_fd, follow_symlinks=False)
        if (len(content) != before.st_size or before.st_size > 512
                or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns
                or (before.st_dev, before.st_ino) != (current.st_dev, current.st_ino)):
            raise ValueError("database registry lock identity changed")
        data = json.loads(content, object_pairs_hook=unique_fields)
        if (not isinstance(data, dict) or set(data) != {"schema", "device", "inode"}
                or any(type(data[key]) is not int for key in ("schema", "device", "inode"))
                or data != {"schema": 1, "device": lock_info.st_dev, "inode": lock_info.st_ino}):
            raise ValueError("database registry lock identity mismatch")
    finally:
        os.close(fd)
    current = os.stat(".databases.lock", dir_fd=directory_fd, follow_symlinks=False)
    if (current.st_dev, current.st_ino) != (lock_info.st_dev, lock_info.st_ino):
        raise ValueError("database registry lock was replaced")


def publish(directory_fd, name, value, owner, group):
    content = (json.dumps(value, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    document(content)
    temporary = ".databases-" + secrets.token_hex(16)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                 0o600, dir_fd=directory_fd)
    try:
        os.fchown(fd, owner, group)
        os.fchmod(fd, 0o640)
        with os.fdopen(fd, "wb", closefd=False) as target:
            target.write(content)
            target.flush()
            os.fsync(fd)
        os.replace(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
        os.fsync(directory_fd)
    finally:
        os.close(fd)
        try:
            os.unlink(temporary, dir_fd=directory_fd)
        except FileNotFoundError:
            pass


def update(bot, expected, replacement, *, path=REGISTRY, fences=FENCES, owner=0):
    checked_bot(bot)
    for row in (expected, replacement):
        if row is not None and binding(row)["botId"] != bot:
            raise ValueError("database binding does not match the requested bot")
    if expected is None and replacement is None:
        raise ValueError("empty database registry operation")
    path = Path(path)
    parent = directory(path.parent, owner)
    try:
        lock, lock_info = open_file(parent, ".databases.lock", owner, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            confirm_lock(parent, lock_info, owner)
            fence = _mutation(bot, fences, owner)
            try:
                directory_fd = directory(fences, owner)
                try:
                    verify_bot_seal(directory_fd, bot, os.fstat(fence), owner)
                finally:
                    os.close(directory_fd)
                registry, group = read_registry(parent, path.name, owner)
                current = next((row for row in registry["bindings"] if row["botId"] == bot), None)
                if current != expected:
                    raise ValueError("database binding changed")
                if current == replacement:
                    return False
                registry["bindings"] = [row for row in registry["bindings"] if row["botId"] != bot]
                if replacement is not None:
                    registry["bindings"].append(replacement)
                registry["bindings"].sort(key=lambda row: row["botId"])
                confirm_lock(parent, lock_info, owner)
                publish(parent, path.name, registry, owner, group)
                return True
            finally:
                os.close(fence)
        finally:
            os.close(lock)
    finally:
        os.close(parent)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bot_id")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("database registry changes require root")
    try:
        raw = sys.stdin.buffer.read(2 * MAX_BYTES + 1)
        if len(raw) > 2 * MAX_BYTES:
            raise ValueError("request too large")
        request = json.loads(raw, object_pairs_hook=unique_fields)
        if not isinstance(request, dict) or set(request) != {"expected", "replacement"}:
            raise ValueError("invalid request")
        changed = update(args.bot_id, request["expected"], request["replacement"])
        print(json.dumps({"botId": args.bot_id, "changed": changed}, separators=(",", ":")))
        return 0
    except Exception:
        print("database registry change failed; inspect state before retrying", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
