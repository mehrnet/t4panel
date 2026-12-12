#!/usr/bin/env python3
"""Authenticate a framed backup before opening its tenant-controlled SQLite file."""
import hashlib
import hmac
import json
import os
from pathlib import Path

import t4panel_stopped_backup_set as stopped
from t4panel_backup_capacity import INBOX_LIMIT
from t4panel_backup_transfer_auth import _file, _signature, verify_bundle
from t4panel_lifecycle import checked_bot
from t4panel_recovery_capture import read_input
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_update_identity import read as read_seal
from t4panel_update_snapshot_auth import DOMAIN as INBOX_DOMAIN
from t4panel_webhook_config import unique_fields


def load_file(root, name, limit):
    fd = os.open(root, DIR)
    try:
        return read_input(fd, name, limit)
    finally:
        os.close(fd)


def header(root, bot, operation, key):
    content = load_file(root, 'set.json', 4096)
    value = json.loads(content, object_pairs_hook=unique_fields)
    schema = value.get('schema') if isinstance(value, dict) else None
    fields = stopped.FIELDS | {'databaseDefaults', 'baseTableCount'} if schema in stopped.DATABASE_SCHEMAS else stopped.FIELDS
    if schema in stopped.JOURNAL_SCHEMAS:
        fields |= {'journalZone', 'journalSha256'}
    if schema in stopped.SESSION_SCHEMAS:
        fields |= {'sessionSha256'}
    if schema in stopped.OBJECT_SCHEMAS:
        fields |= {'databaseObjects', 'databaseRows'}
    if (not isinstance(value, dict) or type(schema) is not int or schema not in stopped.SCHEMAS
            or set(value) != fields or value['botId'] != bot or value['operationId'] != operation
            or any(not isinstance(value[k], str) or not stopped.TAG.fullmatch(value[k])
                   for k in ('backupTag', 'inboxTag', 'tag'))
            or stopped.encoded(value) != content):
        raise ValueError('invalid stopped backup receipt')
    body = {k: v for k, v in value.items() if k != 'tag'}
    expected = hmac.new(key, stopped.DOMAIN + stopped.encoded(body), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, value['tag']):
        raise ValueError('stopped backup receipt authentication failed')
    return value


def inbox(root, bot, operation, key, expected):
    directory = private_root(root / 'inbox', 0)
    if sorted(os.listdir(directory)) != sorted(['manifest.json', f'updates-{bot}.seal', f'updates-{bot}.sqlite3']):
        raise ValueError('invalid backup inbox entries')
    content = load_file(directory, 'manifest.json', 4096)
    manifest = json.loads(content, object_pairs_hook=unique_fields)
    if (not isinstance(manifest, dict)
            or set(manifest) != {'schema', 'botId', 'sha256', 'total', 'queued', 'leased'}
            or type(manifest['schema']) is not int or manifest['schema'] != 1 or manifest['botId'] != bot
            or not isinstance(manifest['sha256'], str) or not stopped.TAG.fullmatch(manifest['sha256'])
            or any(type(manifest[k]) is not int or manifest[k] < 0 for k in ('total', 'queued', 'leased'))
            or manifest['queued'] + manifest['leased'] != manifest['total']):
        raise ValueError('invalid backup inbox manifest')
    token = read_seal(directory, bot, 0)
    encoded = json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode('utf-8')
    prefix = INBOX_DOMAIN + bot.encode('ascii') + b'\0' + operation.encode('ascii') + b'\0'
    actual = hmac.new(key, prefix + token.encode('ascii') + b'\0' + encoded, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(actual, expected):
        raise ValueError('backup inbox authentication failed')
    descriptor = os.open(directory, DIR)
    try:
        fd, before = _file(descriptor, f'updates-{bot}.sqlite3', os.fstat(descriptor).st_dev, INBOX_LIMIT)
        with os.fdopen(fd, 'rb') as source:
            digest = hashlib.file_digest(source, 'sha256').hexdigest()
            if _signature(os.fstat(source.fileno())) != _signature(before):
                raise ValueError('backup inbox changed during authentication')
    finally:
        os.close(descriptor)
    if not hmac.compare_digest(digest, manifest['sha256']):
        raise ValueError('backup inbox digest mismatch')


def verify(root, bot, operation, key):
    checked_bot(bot)
    if (not isinstance(operation, str) or not stopped.OPERATION.fullmatch(operation)
            or not isinstance(key, bytes) or not 32 <= len(key) <= 4096):
        raise ValueError('invalid backup identity')
    root = private_root(Path(root), 0)
    receipt = header(root, bot, operation, key)
    names = ['backup', 'inbox', 'set.json']
    if receipt['schema'] in stopped.JOURNAL_SCHEMAS:
        names.insert(2, 'journal.json')
    if receipt['schema'] in stopped.SESSION_SCHEMAS:
        names.insert(3, 'session.json')
    if sorted(os.listdir(root)) != names:
        raise ValueError('invalid backup entries')
    archive_tag = verify_bundle(root / 'backup', bot, key)
    if not hmac.compare_digest(archive_tag, receipt['backupTag']):
        raise ValueError('backup archive authentication mismatch')
    inbox(root, bot, operation, key, receipt['inboxTag'])
    return stopped.verify(root, bot, operation, key)
