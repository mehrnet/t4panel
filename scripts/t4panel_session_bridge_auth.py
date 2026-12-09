"""Validate and re-sign one bot's bounded legacy browser session."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import time

BOT = re.compile(r"[1-9][0-9]{0,19}\Z", re.ASCII)
ZONE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}\Z", re.ASCII)
HEX = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
FIELDS = {"botId", "sourceZone", "sourceKey", "targetZone", "targetKey", "expiresAt"}


def load(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or info.st_mode & 0o037 or info.st_nlink != 1 or info.st_size > 1024 * 1024):
            raise ValueError("unsafe session bridge configuration")
        with os.fdopen(fd, "rb", closefd=False) as source:
            raw = source.read(1024 * 1024 + 1)
    finally:
        os.close(fd)
    document = json.loads(raw, object_pairs_hook=unique)
    if (not isinstance(document, dict) or set(document) != {"schema", "bots"}
            or type(document["schema"]) is not int or document["schema"] != 1
            or not isinstance(document["bots"], list) or not 1 <= len(document["bots"]) <= 2048):
        raise ValueError("invalid session bridge configuration")
    mappings = {}
    for row in document["bots"]:
        if not isinstance(row, dict) or set(row) != FIELDS:
            raise ValueError("invalid session bridge mapping")
        bot, source, target = row["botId"], row["sourceZone"], row["targetZone"]
        if (not isinstance(bot, str) or not BOT.fullmatch(bot) or bot in mappings
                or not isinstance(source, str) or not ZONE.fullmatch(source)
                or not isinstance(target, str) or not ZONE.fullmatch(target) or source == target
                or any(not isinstance(row[name], str) or not HEX.fullmatch(row[name])
                       for name in ("sourceKey", "targetKey"))
                or type(row["expiresAt"]) is not int or row["expiresAt"] <= 0):
            raise ValueError("invalid session bridge mapping")
        mappings[bot] = row
    return mappings


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate configuration field")
        result[key] = value
    return result


def translate(token, mappings, *, now=None):
    if not isinstance(token, str) or len(token) > 256 or token.count(".") != 1:
        raise ValueError("invalid session")
    claims, signature = token.split(".")
    fields = claims.split(":")
    if len(fields) != 5 or not HEX.fullmatch(signature):
        raise ValueError("invalid session")
    kind, bot, zone, expiration, deadline = fields
    row = mappings.get(bot)
    if row is None or kind not in ("zone", "exchange"):
        raise ValueError("invalid session")
    if (not expiration.isascii() or not expiration.isdecimal() or len(expiration) > 20
            or not deadline.isascii() or not deadline.isdecimal() or len(deadline) > 20):
        raise ValueError("invalid session")
    expiration, deadline = int(expiration), int(deadline)
    now = int(time.time()) if now is None else now
    limit = 30 if kind == "exchange" else 3600
    if not (now < expiration <= now + limit and expiration <= deadline <= now + 28800
            and now < row["expiresAt"] and deadline <= row["expiresAt"]):
        raise ValueError("invalid session")
    if zone == row["sourceZone"]:
        key = bytes.fromhex(row["sourceKey"])
    elif zone == row["targetZone"]:
        key = bytes.fromhex(row["targetKey"])
    else:
        raise ValueError("invalid session")
    expected = hmac.new(key, claims.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise ValueError("invalid session")
    target = f"{kind}:{bot}:{row['targetZone']}:{expiration}:{deadline}"
    signature = hmac.new(bytes.fromhex(row["targetKey"]), target.encode(), hashlib.sha256).hexdigest()
    return bot, target + "." + signature
