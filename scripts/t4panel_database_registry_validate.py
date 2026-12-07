#!/usr/bin/env python3
"""Validate complete database registry documents without exposing secrets."""
import json
import os
import re

from t4panel_webhook_config import unique_fields

MAX_BYTES = 2 * 1024 * 1024
MAX_BOTS = 2048
BOT = re.compile(r"[1-9][0-9]{0,19}\Z", re.ASCII)
SCHEMA = re.compile(r"[A-Za-z0-9_]{1,64}\Z", re.ASCII)
FIELDS = {"botId", "socket", "database", "username", "password", "writable"}


def binding(row):
    if not isinstance(row, dict) or set(row) != FIELDS:
        raise ValueError("invalid database binding")
    bot, socket, schema, user, password, writable = (row[key] for key in
        ("botId", "socket", "database", "username", "password", "writable"))
    if (not isinstance(bot, str) or not BOT.fullmatch(bot)
            or not isinstance(socket, str) or not socket.startswith("/")
            or not isinstance(schema, str) or not SCHEMA.fullmatch(schema)
            or not isinstance(user, str) or not user or not isinstance(password, str) or not password
            or type(writable) is not bool):
        raise ValueError("invalid database binding")
    if any("\0" in item for item in (socket, user, password)) or any(
        len(item.encode("utf-8")) > limit for item, limit in ((socket, 4096), (user, 256), (password, 4096))
    ):
        raise ValueError("invalid database binding")
    return row


def document(content):
    if not 0 < len(content) <= MAX_BYTES:
        raise ValueError("invalid database registry")
    try:
        value = json.loads(content, object_pairs_hook=unique_fields)
        if (not isinstance(value, dict) or set(value) != {"schema", "bindings"}
                or type(value["schema"]) is not int or value["schema"] != 1
                or not isinstance(value["bindings"], list) or len(value["bindings"]) > MAX_BOTS):
            raise ValueError("invalid database registry")
        bots, schemas, users = set(), set(), set()
        for row in value["bindings"]:
            binding(row)
            socket = os.path.realpath(row["socket"]) if os.path.exists(row["socket"]) else row["socket"]
            bot, schema, user = row["botId"], (socket, row["database"]), (socket, row["username"])
            if bot in bots or schema in schemas or user in users:
                raise ValueError("duplicate database binding")
            bots.add(bot)
            schemas.add(schema)
            users.add(user)
        return value
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ValueError("invalid database registry") from None
