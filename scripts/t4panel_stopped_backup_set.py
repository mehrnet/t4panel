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
import t4panel_live_journal_format as journal_format
import t4panel_session_backup_format as session_format
import t4panel_backup_inventory as objects
import t4panel_backup_rows as rows

OPERATION = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)
TAG = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
DOMAIN = b't4panel-stopped-backup-v1\0'
JOURNAL_DOMAIN = b't4panel-stopped-backup-journal-key-v1\0'
SESSION_DOMAIN = b't4panel-stopped-backup-session-key-v1\0'
FIELDS = {'schema', 'botId', 'operationId', 'createdAt', 'backupTag', 'inboxTag', 'tag'}
SQL_NAME = re.compile(r'[A-Za-z0-9_]{1,64}\Z', re.ASCII)
SCHEMAS = (1, 2, 3, 4, 5, 6, 7)
DATABASE_SCHEMAS = (2, 3, 4, 5, 6, 7)
JOURNAL_SCHEMAS = (3, 4, 6, 7)
SESSION_SCHEMAS = (4, 7)
OBJECT_SCHEMAS = (5, 6, 7)


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')


def journal_key(key):
    return hmac.new(key, JOURNAL_DOMAIN, hashlib.sha256).digest()


def session_key(key):
    return hmac.new(key, SESSION_DOMAIN, hashlib.sha256).digest()


def journal_digest(root, bot, operation, key, zone):
    directory = os.open(root, DIR)
    try:
        data = read_input(directory, 'journal.json', journal_format.MAX_BYTES)
    finally:
        os.close(directory)
    journal_format.verify(data, bot, zone, operation, journal_key(key))
    return hashlib.sha256(data).hexdigest()


def session_digest(root, bot, operation, key, zone):
    directory = os.open(root, DIR)
    try:
        data = read_input(directory, 'session.json', session_format.MAX_BYTES)
    finally:
        os.close(directory)
    session_format.verify(data, bot, zone, operation, session_key(key))
    return hashlib.sha256(data).hexdigest()


def make(root, bot, operation, key, created_at, *, defaults=None, base_table_count=None, journal_zone=None,
         session_included=False, object_inventory=None, row_inventory=None):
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
    if journal_zone is not None:
        if body['schema'] != 2:
            raise ValueError('journal backup requires database metadata')
        digest = journal_digest(root, bot, operation, key, journal_zone)
        body.update(schema=3, journalZone=journal_zone, journalSha256=digest)
    if type(session_included) is not bool:
        raise ValueError('invalid session backup option')
    if session_included:
        if body['schema'] != 3:
            raise ValueError('session backup requires a journal observation')
        body.update(schema=4, sessionSha256=session_digest(root, bot, operation, key, journal_zone))
    if object_inventory is not None or row_inventory is not None:
        if body['schema'] not in (2, 3, 4):
            raise ValueError('object inventory requires database metadata')
        body.update(schema={2: 5, 3: 6, 4: 7}[body['schema']],
                    databaseObjects=objects.validate(object_inventory, base_table_count),
                    databaseRows=rows.validate(row_inventory, base_table_count))
    body['tag'] = hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()
    return encoded(body)


def verify(root, bot, operation, key):
    checked_bot(bot)
    root = private_root(Path(root), 0)
    directory = os.open(root, DIR)
    try:
        names = sorted(os.listdir(directory))
        content = read_input(directory, 'set.json', 4096)
    finally:
        os.close(directory)
    value = json.loads(content, object_pairs_hook=unique_fields)
    schema = value.get('schema') if isinstance(value, dict) else None
    fields = FIELDS | {'databaseDefaults', 'baseTableCount'} if schema in DATABASE_SCHEMAS else FIELDS
    if schema in JOURNAL_SCHEMAS:
        fields |= {'journalZone', 'journalSha256'}
    if schema in SESSION_SCHEMAS:
        fields |= {'sessionSha256'}
    if schema in OBJECT_SCHEMAS:
        fields |= {'databaseObjects', 'databaseRows'}
    expected_names = ['backup', 'inbox', 'set.json']
    if schema in JOURNAL_SCHEMAS:
        expected_names.insert(2, 'journal.json')
    if schema in SESSION_SCHEMAS:
        expected_names.insert(3, 'session.json')
    if (not isinstance(value, dict) or set(value) != fields or type(schema) is not int
            or schema not in SCHEMAS or names != expected_names or value['botId'] != bot or value['operationId'] != operation
            or type(value['createdAt']) is not int or not 0 <= value['createdAt'] <= 8_640_000_000
            or any(not isinstance(value[field], str) or not TAG.fullmatch(value[field])
                   for field in ('backupTag', 'inboxTag', 'tag'))
            or encoded(value) != content):
        raise ValueError('invalid stopped backup receipt')
    metadata = ({'defaults': value['databaseDefaults'], 'base_table_count': value['baseTableCount']}
                if schema in DATABASE_SCHEMAS else {})
    if schema in JOURNAL_SCHEMAS:
        metadata['journal_zone'] = value['journalZone']
    if schema in SESSION_SCHEMAS:
        metadata['session_included'] = True
    if schema in OBJECT_SCHEMAS:
        metadata['object_inventory'] = value['databaseObjects']
        metadata['row_inventory'] = value['databaseRows']
    expected = make(root, bot, operation, key, value['createdAt'], **metadata)
    if not hmac.compare_digest(content, expected):
        raise ValueError('stopped backup authentication failed')
    result = {'botId': bot, 'operationId': operation, 'verified': True,
              'databaseDefaultsCaptured': schema in DATABASE_SCHEMAS, 'telegramStateIncluded': False,
              'externalWritersFenced': False, 'safeToActivate': False}
    if schema in DATABASE_SCHEMAS:
        result.update(databaseDefaults=value['databaseDefaults'], baseTableCount=value['baseTableCount'])
    if schema in JOURNAL_SCHEMAS:
        result['writeJournalIncluded'] = True
    if schema in SESSION_SCHEMAS:
        result['sessionStateIncluded'] = True
    if schema in OBJECT_SCHEMAS:
        result['databaseObjects'] = value['databaseObjects']
        result['databaseRows'] = value['databaseRows']
    return result
