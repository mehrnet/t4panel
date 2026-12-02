#!/usr/bin/env python3
"""Isolated webhook ingestion: authenticate and commit before success."""
import hmac
import json
import sqlite3

from t4panel_lifecycle import checked_bot
from t4panel_local_webhook import SECRET
from t4panel_update_store import InboxError, MAX_PAYLOAD, UpdateStore
from t4panel_webhook_config import load, unique_fields


def _invalid_constant(_value):
    raise ValueError('invalid JSON constant')


def accept(bot, supplied_secret, body, *, config_root, inbox_root, owner=0):
    """Return an HTTP status; 200 means the update or its receipt is durable.

    The caller must enforce request framing, size and loopback-only transport.
    This candidate does not start a server or expose an endpoint.
    """
    try:
        checked_bot(bot)
    except ValueError:
        return 404
    try:
        _client, _target, secret, _updates = load(bot, root=config_root, owner=owner)
    except (ValueError, OSError):
        return 503
    if (secret is None or not isinstance(supplied_secret, str)
            or not SECRET.fullmatch(supplied_secret)
            or not hmac.compare_digest(secret, supplied_secret)):
        return 403
    if not isinstance(body, bytes):
        return 400
    if len(body) > MAX_PAYLOAD:
        return 413
    try:
        update = json.loads(body, object_pairs_hook=unique_fields,
                            parse_constant=_invalid_constant)
        store = UpdateStore(bot, inbox_root, owner=owner)
        try:
            store.enqueue(update)
        finally:
            store.close()
    except (ValueError, TypeError, UnicodeError, RecursionError):
        return 400
    except (InboxError, sqlite3.Error, OSError):
        return 503
    return 200
