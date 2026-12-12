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
import t4panel_session_transfer_format as sessions

DOMAIN = b't4panel-complete-recovery-v1\x00'
SESSION_DOMAIN = b't4panel-complete-recovery-v2\x00'


def receipt(root, bot, source, target, epoch, operation, key, telegram_tag):
    identity(bot, source, target, epoch, operation, key)
    mapped = root / 'workspace' / mapped_names(bot, operation)[1]
    body = {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
            'operationId': operation, 'setSha256': hashlib.sha256(read_receipt(root / 'source')).hexdigest(),
            'mappedSha256': hashlib.sha256(read_private(mapped, 'ready.json', 4096)).hexdigest(),
            'telegramTag': telegram_tag}
    domain = DOMAIN
    if os.path.lexists(root / 'session.json'):
        raw = read_private(root, 'session.json', sessions.MAX_BYTES)
        sessions.validate(raw, bot, source, target, epoch, operation, key)
        body.update({'schema': 2, 'sessionSha256': hashlib.sha256(raw).hexdigest()})
        domain = SESSION_DOMAIN
    body['tag'] = hmac.new(key, domain + encoded(body), hashlib.sha256).hexdigest()
    return encoded(body)


def verify(path, bot, source, target, epoch, operation, key, token):
    identity(bot, source, target, epoch, operation, key)
    derived = _key(bot, token, operation, key)
    root = private_root(Path(path), 0)
    data = read_private(root, 'complete.json', 4096)
    value = json.loads(data, object_pairs_hook=unique_fields)
    if not isinstance(value, dict) or type(value.get('schema')) is not int or value['schema'] not in (1, 2):
        raise ValueError('invalid recovery package receipt')
    expected = ['complete.json', 'session.json', 'source', 'telegram', 'workspace'] if value['schema'] == 2 else ['complete.json', 'source', 'telegram', 'workspace']
    if sorted(os.listdir(root)) != expected:
        raise ValueError('incomplete recovery package')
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
    return {**result, 'telegramStateIncluded': True, 'sessionStateIncluded': value['schema'] == 2,
            'sourceComplete': False, 'safeToActivate': False}
