#!/usr/bin/env python3
"""Atomic root-owned membership store for the shared cron scheduler."""
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile


ROSTER = Path("/etc/t4panel-scheduler/bots.json")
LOCK = Path("/var/lib/t4panel-lifecycle/scheduler-roster.lock")
MAX_BYTES = 256 * 1024
MAX_BOTS = 2048
BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
PILOT_BOTS = frozenset(("8863203143", "8973044179"))


def enrolled_bots(path=Path("/etc/t4panel/tenants.json")):
    """Read the operator's enrollment list. Older zones retain their pilot roster."""
    if os.path.realpath(path.parent) != str(path.parent):
        raise ValueError("unsafe enrollment directory")
    try:
        directory = path.parent.stat()
    except FileNotFoundError:
        return PILOT_BOTS
    if directory.st_uid != 0 or directory.st_mode & 0o022:
        raise ValueError("unsafe enrollment directory")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return PILOT_BOTS
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or info.st_mode & 0o022 or info.st_size > MAX_BYTES):
            raise ValueError("unsafe enrollment file")
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("oversized enrollment file")
    bots = json.loads(data)
    if (not isinstance(bots, list) or len(bots) > MAX_BOTS
            or any(not isinstance(b, str) or not BOT_ID.fullmatch(b) for b in bots)
            or len(set(bots)) != len(bots)):
        raise ValueError("invalid zone enrollment")
    return frozenset(bots)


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

    def _document(self, *, missing_ok=False):
        self._directory(self.path.parent)
        try:
            descriptor = os.open(
                self.path,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
            )
        except FileNotFoundError:
            if missing_ok:
                return {"schema": 1, "botIds": [], "revisions": {}}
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
        if (not isinstance(document, dict) or set(document) not in
                ({"schema", "botIds"}, {"schema", "botIds", "revisions"})
                or document["schema"] != 1 or not isinstance(document["botIds"], list)
                or len(document["botIds"]) > MAX_BOTS):
            raise ValueError("invalid scheduler roster document")
        bots = document["botIds"]
        if (any(not isinstance(bot, str) or not BOT_ID.fullmatch(bot) for bot in bots)
                or len(set(bots)) != len(bots)):
            raise ValueError("invalid or duplicate scheduler bot ID")
        revisions = document.get("revisions", {})
        if (not isinstance(revisions, dict) or len(revisions) > MAX_BOTS
                or len(set(bots) | set(revisions)) > MAX_BOTS
                or any(not isinstance(bot, str) or not BOT_ID.fullmatch(bot)
                       or not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value)
                       for bot, value in revisions.items())):
            raise ValueError("invalid scheduler roster revisions")
        return {"schema": 1, "botIds": bots, "revisions": revisions}

    def _read(self, *, missing_ok=False):
        return self._document(missing_ok=missing_ok)["botIds"]

    def read(self, *, missing_ok=False):
        return self._read(missing_ok=missing_ok)

    def enabled(self, bot):
        if not isinstance(bot, str) or not BOT_ID.fullmatch(bot):
            raise ValueError("invalid bot ID")
        return bot in self._read(missing_ok=True)

    def revision(self, bot):
        if not isinstance(bot, str) or not BOT_ID.fullmatch(bot):
            raise ValueError("invalid bot ID")
        return self._document(missing_ok=True)["revisions"].get(bot)

    def set_enabled(self, bot, enabled):
        if (not isinstance(bot, str) or bot not in enrolled_bots() or not BOT_ID.fullmatch(bot)
                or type(enabled) is not bool):
            raise ValueError("scheduler control is limited to enrolled bots")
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
            document = self._document(missing_ok=True)
            bots = document["botIds"]
            changed = bot not in bots if enabled else bot in bots
            needs_ack = bot not in document["revisions"]
            if not changed and not needs_ack:
                return bots
            updated = (sorted((*bots, bot)) if enabled and changed
                       else [item for item in bots if item != bot] if changed else bots)
            if len(updated) > MAX_BOTS:
                raise ValueError("scheduler tenant limit reached")
            revisions = document["revisions"]
            revisions[bot] = secrets.token_hex(16)
            if len(revisions) > MAX_BOTS:
                raise ValueError("scheduler revision limit reached")
            self._write(updated, revisions)
            return updated
        finally:
            os.close(descriptor)

    def retire_revision(self, bot, revision):
        if (bot not in enrolled_bots() or not isinstance(revision, str)
                or not re.fullmatch(r"[0-9a-f]{32}", revision)):
            raise ValueError("invalid scheduler revision retirement")
        self._directory(self.lock_path.parent)
        descriptor = os.open(self.lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
                             | os.O_CLOEXEC | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.root_uid
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError("unsafe scheduler roster lock")
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            document = self._document(missing_ok=True)
            if bot in document["botIds"] or document["revisions"].get(bot) != revision:
                return False
            del document["revisions"][bot]
            self._write(document["botIds"], document["revisions"])
            return True
        finally:
            os.close(descriptor)

    def _write(self, bots, revisions):
        if len(set(bots) | set(revisions)) > MAX_BOTS:
            raise ValueError("scheduler tracked tenant limit reached")
        content = (json.dumps({"schema": 1, "botIds": bots, "revisions": revisions},
                              separators=(",", ":"))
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
