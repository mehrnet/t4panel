#!/usr/bin/env python3
"""Bind an offline legacy inbox copy to one test bot and migration operation."""
import hashlib
import hmac
import json

from t4panel_lifecycle import checked_bot
from t4panel_migration_fence import OPERATION
from t4panel_telegram_install_journal import HEX64
from t4panel_legacy_inbox_scan import scan


def _validate(bot, operation, epoch, key):
    checked_bot(bot)
    if (not isinstance(operation, str) or not OPERATION.fullmatch(operation)
            or type(epoch) is not int or not 1 <= epoch <= 9_007_199_254_740_991
            or not isinstance(key, bytes) or not 32 <= len(key) <= 64):
        raise ValueError('invalid legacy inbox snapshot identity')


def _tag(bot, operation, epoch, key, digest):
    value = json.dumps(['t4panel-legacy-inbox-v1', bot, operation, epoch, digest],
                       ensure_ascii=True, separators=(',', ':')).encode()
    return hmac.new(key, value, hashlib.sha256).hexdigest()


def sign_snapshot(bot, operation, epoch, key, root, *, owner=0):
    """Authenticate a protected offline copy; this does not prove source completeness."""
    _validate(bot, operation, epoch, key)
    snapshot = scan(root, owner)
    return {'botId': bot, 'operationId': operation, 'epoch': epoch, 'digest': snapshot['digest'],
            'tag': _tag(bot, operation, epoch, key, snapshot['digest']),
            'pending': len(snapshot['pending']), 'done': len(snapshot['done']) + len(snapshot['fallbackDone'])}


def verify_snapshot(bot, operation, epoch, key, tag, root, owner):
    _validate(bot, operation, epoch, key)
    if not isinstance(tag, str) or not HEX64.fullmatch(tag):
        raise ValueError('invalid legacy inbox authentication tag')
    snapshot = scan(root, owner)
    expected = _tag(bot, operation, epoch, key, snapshot['digest'])
    if not hmac.compare_digest(expected, tag):
        raise ValueError('legacy inbox authentication failed')
    return snapshot
