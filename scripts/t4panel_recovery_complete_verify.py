#!/usr/bin/env python3
"""Authenticate a private recovery package without activating its contents."""
import hashlib
import hmac
import json
import os
from pathlib import Path

from t4panel_recovery_identity_stage import names as mapped_names
from t4panel_recovery_identity_verify import verify as verify_mapped
from t4panel_recovery_inbox_tls import read_receipt
from t4panel_recovery_workspace_verify import read_private
from t4panel_telegram_install_paths import private_root
from t4panel_telegram_state_snapshot import _key
from t4panel_telegram_state_tls import TAG, _authenticate
from t4panel_webhook_config import unique_fields
from t4panel_write_transfer_format import encoded, identity

DOMAIN = b't4panel-complete-recovery-v1\x00'


def receipt(root, bot, source, target, epoch, operation, key, telegram_tag):
    identity(bot, source, target, epoch, operation, key)
    mapped = root / 'workspace' / mapped_names(bot, operation)[1]
    body = {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
            'operationId': operation, 'setSha256': hashlib.sha256(read_receipt(root / 'source')).hexdigest(),
            'mappedSha256': hashlib.sha256(read_private(mapped, 'ready.json', 4096)).hexdigest(),
            'telegramTag': telegram_tag}
    body['tag'] = hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()
    return encoded(body)


def verify(path, bot, source, target, epoch, operation, key, token):
    identity(bot, source, target, epoch, operation, key)
    derived = _key(bot, token, operation, key)
    root = private_root(Path(path), 0)
    if sorted(os.listdir(root)) != ['complete.json', 'source', 'telegram', 'workspace']:
        raise ValueError('incomplete recovery package')
    data = read_private(root, 'complete.json', 4096)
    value = json.loads(data, object_pairs_hook=unique_fields)
    tag = value.get('telegramTag') if isinstance(value, dict) else None
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        raise ValueError('invalid Telegram state tag')
    workspace = private_root(root / 'workspace', 0)
    name = mapped_names(bot, operation)[1]
    if os.listdir(workspace) != [name]:
        raise ValueError('unexpected mapped recovery contents')
    result = verify_mapped(workspace / name, root / 'source', bot, source, target, epoch, operation, key)
    telegram = private_root(root / 'telegram', 0)
    archive = f'telegram-state-{bot}-{operation}.tar.gz'
    if os.listdir(telegram) != [archive]:
        raise ValueError('unexpected Telegram recovery contents')
    _authenticate(telegram / archive, bot, derived, tag, 0)
    if not hmac.compare_digest(data, receipt(root, bot, source, target, epoch, operation, key, tag)):
        raise ValueError('recovery package authentication failed')
    return {**result, 'telegramStateIncluded': True, 'sourceComplete': False, 'safeToActivate': False}
