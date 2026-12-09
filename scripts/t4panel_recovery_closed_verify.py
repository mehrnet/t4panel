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


def receipt(root, bot, source, target, epoch, operation, key, telegram_tag):
    identity(bot, source, target, epoch, operation, key)
    body = {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
            'operationId': operation, 'setSha256': hashlib.sha256(read_receipt(root / 'source')).hexdigest(),
            'telegramTag': telegram_tag}
    body['tag'] = hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()
    return encoded(body)


def verify(path, bot, source, target, epoch, operation, key, token):
    identity(bot, source, target, epoch, operation, key)
    derived = _key(bot, token, operation, key)
    root = private_root(Path(path), 0)
    if sorted(os.listdir(root)) != ['closed.json', 'source', 'telegram']:
        raise ValueError('incomplete closed recovery set')
    raw = read_private(root, 'closed.json', 4096)
    value = json.loads(raw, object_pairs_hook=unique_fields)
    tag = value.get('telegramTag') if isinstance(value, dict) else None
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        raise ValueError('invalid Telegram state tag')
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
