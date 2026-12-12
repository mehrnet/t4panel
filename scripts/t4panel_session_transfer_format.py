#!/usr/bin/env python3
"""Authenticate one bot's bounded session state for a specific zone handoff."""
import hashlib
import hmac
import json
import re

from t4panel_webhook_config import unique_fields
from t4panel_write_transfer_format import encoded, identity

DOMAIN = b't4panel-session-transfer-v1\x00'
FIELDS = {'schema', 'botId', 'source', 'target', 'epoch', 'operationId', 'cutoff', 'latestIssued', 'tag'}
TAG = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
MAX_TIME = 9_007_199_254_740_991
MAX_BYTES = 4096


def build(bot, source, target, epoch, operation, key, cutoff, latest):
    identity(bot, source, target, epoch, operation, key)
    body = {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
            'operationId': operation, 'cutoff': cutoff, 'latestIssued': latest}
    body['tag'] = hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()
    return validate(encoded(body), bot, source, target, epoch, operation, key)


def validate(raw, bot, source, target, epoch, operation, key):
    identity(bot, source, target, epoch, operation, key)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
        raise ValueError('invalid session transfer size')
    value = json.loads(raw, object_pairs_hook=unique_fields)
    if (not isinstance(value, dict) or set(value) != FIELDS or type(value['schema']) is not int
            or value['schema'] != 1 or value['botId'] != bot or value['source'] != source
            or value['target'] != target or type(value['epoch']) is not int or value['epoch'] != epoch
            or value['operationId'] != operation or any(type(value[name]) is not int
                or not 0 <= value[name] <= MAX_TIME for name in ('cutoff', 'latestIssued'))
            or not isinstance(value['tag'], str) or not TAG.fullmatch(value['tag'])
            or encoded(value) != raw):
        raise ValueError('invalid session transfer')
    body = {name: item for name, item in value.items() if name != 'tag'}
    expected = hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(value['tag'], expected):
        raise ValueError('session transfer authentication failed')
    return value
