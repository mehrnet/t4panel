#!/usr/bin/env python3
"""Atomic root-owned membership store for the shared cron scheduler."""
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile


ROSTER = Path("/etc/t4panel-scheduler/bots.json")
LOCK = Path("/var/lib/t4panel-lifecycle/scheduler-roster.lock")
MAX_BYTES = 64 * 1024
MAX_BOTS = 2048
BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
APPROVED_BOTS = frozenset(("8863203143", "8973044179"))


class Roster:
    def __init__(self, path=ROSTER, lock_path=LOCK, *, root_uid=0, root_gid=0):
        self.path = Path(path)
        self.lock_path = Path(lock_path)
        self.root_uid = root_uid
        self.root_gid = root_gid

    def _directory(self, path):
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != self.root_uid
                or info.st_mode & 0o022 or os.path.realpath(path) != str(path)):
            raise ValueError(f"unsafe scheduler roster directory: {path}")

    def _read(self, *, missing_ok=False):
        self._directory(self.path.parent)
        try:
            descriptor = os.open(
                self.path,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
            )
        except FileNotFoundError:
            if missing_ok:
                return []
            raise
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.root_uid
                    or info.st_nlink != 1 or info.st_size > MAX_BYTES
                    or info.st_mode & 0o022):
                raise ValueError("unsafe scheduler roster file")
            chunks = bytearray()
            while len(chunks) <= MAX_BYTES:
                part = os.read(descriptor, min(8192, MAX_BYTES + 1 - len(chunks)))
                if not part:
                    break
                chunks.extend(part)
            if len(chunks) > MAX_BYTES:
                raise ValueError("scheduler roster exceeds its size limit")
        finally:
            os.close(descriptor)
        document = json.loads(chunks)
        if (not isinstance(document, dict) or set(document) != {"schema", "botIds"}
                or document["schema"] != 1 or not isinstance(document["botIds"], list)
                or len(document["botIds"]) > MAX_BOTS):
            raise ValueError("invalid scheduler roster document")
        bots = document["botIds"]
        if (any(not isinstance(bot, str) or not BOT_ID.fullmatch(bot) for bot in bots)
                or len(set(bots)) != len(bots)):
            raise ValueError("invalid or duplicate scheduler bot ID")
        return bots

    def read(self, *, missing_ok=False):
        return self._read(missing_ok=missing_ok)

    def enabled(self, bot):
        if not isinstance(bot, str) or not BOT_ID.fullmatch(bot):
            raise ValueError("invalid bot ID")
        return bot in self._read(missing_ok=True)

    def set_enabled(self, bot, enabled):
        if (not isinstance(bot, str) or bot not in APPROVED_BOTS or not BOT_ID.fullmatch(bot)
                or type(enabled) is not bool):
            raise ValueError("scheduler control is limited to the approved test bots")
        self._directory(self.lock_path.parent)
        descriptor = os.open(
            self.lock_path,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
            0o600,
        )
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.root_uid
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError("unsafe scheduler roster lock")
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            bots = self._read(missing_ok=True)
            changed = bot not in bots if enabled else bot in bots
            if not changed:
                return bots
            updated = sorted((*bots, bot)) if enabled else [item for item in bots if item != bot]
            if len(updated) > MAX_BOTS:
                raise ValueError("scheduler tenant limit reached")
            self._write(updated)
            return updated
        finally:
            os.close(descriptor)

    def _write(self, bots):
        content = (json.dumps({"schema": 1, "botIds": bots}, separators=(",", ":"))
                   + "\n").encode()
        if len(content) > MAX_BYTES:
            raise ValueError("scheduler roster exceeds its size limit")
        descriptor, temporary = tempfile.mkstemp(prefix=".bots.", dir=self.path.parent)
        try:
            os.fchmod(descriptor, 0o644)
            os.fchown(descriptor, self.root_uid, self.root_gid)
            with os.fdopen(descriptor, "wb") as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.path)
            directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
