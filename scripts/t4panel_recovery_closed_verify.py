#!/usr/bin/env python3
"""Authenticate a coordinated recovery set and its closed Telegram snapshot."""
import hashlib
import hmac
import json
import os
from pathlib import Path

from t4panel_recovery_inbox import verify_set
from t4panel_recovery_inbox_tls import read_receipt
from t4panel_recovery_workspace_verify import read_private
from t4panel_telegram_install_paths import private_root
from t4panel_telegram_state_snapshot import _key
from t4panel_telegram_state_tls import TAG, _authenticate
from t4panel_webhook_config import unique_fields
from t4panel_write_transfer_format import encoded, identity

DOMAIN = b't4panel-closed-recovery-v1\x00'
FIELDS = {'schema', 'botId', 'source', 'target', 'epoch', 'operationId', 'setSha256', 'telegramTag', 'tag'}


def receipt(root, bot, source, target, epoch, operation, key, telegram_tag):
    identity(bot, source, target, epoch, operation, key)
    body = {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
            'operationId': operation, 'setSha256': hashlib.sha256(read_receipt(root / 'source')).hexdigest(),
            'telegramTag': telegram_tag}
    body['tag'] = hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()
    return encoded(body)


def validate(raw, bot, source, target, epoch, operation, key):
    identity(bot, source, target, epoch, operation, key)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 4096:
        raise ValueError('invalid closed recovery receipt')
    value = json.loads(raw, object_pairs_hook=unique_fields)
    if (not isinstance(value, dict) or set(value) != FIELDS or type(value['schema']) is not int
            or value['schema'] != 1 or value['botId'] != bot or value['source'] != source
            or value['target'] != target or type(value['epoch']) is not int or value['epoch'] != epoch
            or value['operationId'] != operation or any(not isinstance(value[field], str)
                or not TAG.fullmatch(value[field]) for field in ('setSha256', 'telegramTag', 'tag'))
            or encoded(value) != raw):
        raise ValueError('invalid closed recovery receipt')
    body = {name: item for name, item in value.items() if name != 'tag'}
    if not hmac.compare_digest(value['tag'], hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()):
        raise ValueError('closed recovery receipt authentication failed')
    return value


def verify(path, bot, source, target, epoch, operation, key, token):
    identity(bot, source, target, epoch, operation, key)
    derived = _key(bot, token, operation, key)
    root = private_root(Path(path), 0)
    if sorted(os.listdir(root)) != ['closed.json', 'source', 'telegram']:
        raise ValueError('incomplete closed recovery set')
    raw = read_private(root, 'closed.json', 4096)
    value = validate(raw, bot, source, target, epoch, operation, key)
    tag = value['telegramTag']
    verify_set(root / 'source', bot, source, target, epoch, operation, key)
    telegram = private_root(root / 'telegram', 0)
    archive = f'telegram-state-{bot}-{operation}.tar.gz'
    if os.listdir(telegram) != [archive]:
        raise ValueError('unexpected Telegram state contents')
    _authenticate(telegram / archive, bot, derived, tag, 0)
    if not hmac.compare_digest(raw, receipt(root, bot, source, target, epoch, operation, key, tag)):
        raise ValueError('closed recovery set authentication failed')
    return {'botId': bot, 'operationId': operation, 'verified': True, 'telegramStateIncluded': True,
            'sourceComplete': False, 'safeToActivate': False}
