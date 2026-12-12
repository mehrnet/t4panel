#!/usr/bin/env python3
"""Authenticate a point-in-time session state within a test-bot backup."""
import hashlib
import hmac
import json

from t4panel_live_journal_format import identity
from t4panel_session_transfer_format import MAX_TIME, TAG
from t4panel_webhook_config import unique_fields
from t4panel_write_transfer_format import encoded

DOMAIN = b't4panel-session-backup-v1\0'
MAX_BYTES = 4096
FIELDS = {'schema', 'botId', 'zone', 'operationId', 'cutoff', 'latestIssued', 'tag'}


def build(bot, zone, operation, key, cutoff, latest):
    identity(bot, zone, operation, key)
    body = {'schema': 1, 'botId': bot, 'zone': zone, 'operationId': operation,
            'cutoff': cutoff, 'latestIssued': latest}
    data = encoded({**body, 'tag': hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()})
    verify(data, bot, zone, operation, key)
    return data


def verify(data, bot, zone, operation, key):
    identity(bot, zone, operation, key)
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
        raise ValueError('invalid session backup size')
    value = json.loads(data, object_pairs_hook=unique_fields)
    if (not isinstance(value, dict) or set(value) != FIELDS or type(value['schema']) is not int
            or value['schema'] != 1 or value['botId'] != bot or value['zone'] != zone
            or value['operationId'] != operation or any(type(value[name]) is not int
                or not 0 <= value[name] <= MAX_TIME for name in ('cutoff', 'latestIssued'))
            or not isinstance(value['tag'], str) or not TAG.fullmatch(value['tag']) or encoded(value) != data):
        raise ValueError('invalid session backup')
    body = {name: item for name, item in value.items() if name != 'tag'}
    expected = hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(value['tag'], expected):
        raise ValueError('session backup authentication failed')
    return value
