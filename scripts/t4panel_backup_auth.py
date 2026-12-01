#!/usr/bin/env python3
"""Authenticate offline backup archives with a separately managed secret."""
import hashlib
import hmac
import os
import stat

import t4panel_backup_manifest as spec


DOMAIN = b"t4panel-backup-v1\x00"


def read_key(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600
                or not 32 <= info.st_size <= 4096):
            raise ValueError("unsafe backup authentication key")
        key = os.read(descriptor, 4097)
        if len(key) != info.st_size:
            raise ValueError("backup authentication key changed while reading")
        return key
    finally:
        os.close(descriptor)


def signature(source, bot, key):
    if not isinstance(bot, str) or not spec.BOT.fullmatch(bot) or not isinstance(key, bytes) or len(key) < 32:
        raise ValueError("invalid backup authentication parameters")
    mac = hmac.new(key, DOMAIN + bot.encode("ascii") + b"\x00", hashlib.sha256)
    while chunk := source.read(1024 * 1024):
        mac.update(chunk)
    return mac.hexdigest()


def authenticate(source, bot, key, expected):
    if not isinstance(expected, str) or not spec.HASH.fullmatch(expected):
        raise ValueError("invalid backup authentication tag")
    if not hmac.compare_digest(signature(source, bot, key), expected):
        raise ValueError("backup authentication failed")
