#!/usr/bin/env python3
"""Authenticate a stopped test-bot backup together with its update inbox."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re

from t4panel_backup_transfer_auth import verify_bundle
from t4panel_lifecycle import checked_bot
from t4panel_recovery_capture import read_input
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_update_snapshot_auth import signature as inbox_signature
from t4panel_webhook_config import unique_fields

OPERATION = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)
TAG = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
DOMAIN = b't4panel-stopped-backup-v1\0'
FIELDS = {'schema', 'botId', 'operationId', 'createdAt', 'backupTag', 'inboxTag', 'tag'}
SQL_NAME = re.compile(r'[A-Za-z0-9_]{1,64}\Z', re.ASCII)


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')


def make(root, bot, operation, key, created_at, *, defaults=None, base_table_count=None):
    checked_bot(bot)
    if (not isinstance(operation, str) or not OPERATION.fullmatch(operation)
            or not isinstance(key, bytes) or not 32 <= len(key) <= 4096
            or type(created_at) is not int or not 0 <= created_at <= 8_640_000_000):
        raise ValueError('invalid stopped backup identity')
    root = private_root(Path(root), 0)
    inbox = private_root(root / 'inbox', 0)
    if sorted(os.listdir(inbox)) != sorted(['manifest.json', f'updates-{bot}.seal', f'updates-{bot}.sqlite3']):
        raise ValueError('stopped backup inbox is incomplete')
    body = {'schema': 1, 'botId': bot, 'operationId': operation, 'createdAt': created_at,
            'backupTag': verify_bundle(root / 'backup', bot, key),
            'inboxTag': inbox_signature(bot, inbox, operation, key)}
    if defaults is not None or base_table_count is not None:
        if (not isinstance(defaults, dict) or set(defaults) != {'characterSet', 'collation'}
                or any(not isinstance(value, str) or not SQL_NAME.fullmatch(value) for value in defaults.values())
                or type(base_table_count) is not int or not 0 <= base_table_count <= 5000):
            raise ValueError('invalid stopped backup database metadata')
        body.update(schema=2, databaseDefaults=defaults, baseTableCount=base_table_count)
    body['tag'] = hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()
    return encoded(body)


def verify(root, bot, operation, key):
    checked_bot(bot)
    root = private_root(Path(root), 0)
    directory = os.open(root, DIR)
    try:
        if sorted(os.listdir(directory)) != ['backup', 'inbox', 'set.json']:
            raise ValueError('stopped backup set is incomplete')
        content = read_input(directory, 'set.json', 4096)
    finally:
        os.close(directory)
    value = json.loads(content, object_pairs_hook=unique_fields)
    schema = value.get('schema') if isinstance(value, dict) else None
    fields = FIELDS | {'databaseDefaults', 'baseTableCount'} if schema == 2 else FIELDS
    if (not isinstance(value, dict) or set(value) != fields or type(schema) is not int
            or schema not in (1, 2) or value['botId'] != bot or value['operationId'] != operation
            or type(value['createdAt']) is not int or not 0 <= value['createdAt'] <= 8_640_000_000
            or any(not isinstance(value[field], str) or not TAG.fullmatch(value[field])
                   for field in ('backupTag', 'inboxTag', 'tag'))
            or encoded(value) != content):
        raise ValueError('invalid stopped backup receipt')
    metadata = ({'defaults': value['databaseDefaults'], 'base_table_count': value['baseTableCount']}
                if schema == 2 else {})
    expected = make(root, bot, operation, key, value['createdAt'], **metadata)
    if not hmac.compare_digest(content, expected):
        raise ValueError('stopped backup authentication failed')
    result = {'botId': bot, 'operationId': operation, 'verified': True,
              'databaseDefaultsCaptured': schema == 2, 'telegramStateIncluded': False,
              'externalWritersFenced': False, 'safeToActivate': False}
    if schema == 2:
        result.update(databaseDefaults=value['databaseDefaults'], baseTableCount=value['baseTableCount'])
    return result
