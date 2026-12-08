#!/usr/bin/env python3
"""Read and validate a prepared pilot credential without disclosing it."""
import hashlib
import hmac
import json
import os
import re

from t4panel_database_registry_writer import open_file
from t4panel_lifecycle import checked_bot
from t4panel_webhook_config import unique_fields

LIMIT = 8192


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            info.st_uid, info.st_gid, info.st_mode, info.st_nlink)


def read(parent, name):
    descriptor, before = open_file(parent, name, 0, 0o600)
    try:
        if not 0 < before.st_size <= LIMIT:
            raise ValueError('invalid credential record size')
        with os.fdopen(descriptor, 'rb', closefd=False) as source:
            content = source.read(LIMIT + 1)
        if (len(content) != before.st_size or stamp(before) != stamp(os.fstat(descriptor))
                or stamp(before) != stamp(os.stat(name, dir_fd=parent, follow_symlinks=False))):
            raise ValueError('credential record changed while reading')
        return content, stamp(before)
    finally:
        os.close(descriptor)


def load(parent, bot, purpose, binding):
    checked_bot(bot)
    if purpose not in ('runtime', 'panel') or binding['botId'] != bot:
        raise ValueError('invalid credential identity')
    raw, record_stamp = read(parent, f'{bot}.{purpose}.json')
    receipt_raw, receipt_stamp = read(parent, f'{bot}.{purpose}.ready')
    record = json.loads(raw, object_pairs_hook=unique_fields)
    receipt = json.loads(receipt_raw, object_pairs_hook=unique_fields)
    keys = {'schema', 'botId', 'purpose', 'socket', 'database', 'username', 'password'}
    if (not isinstance(record, dict) or set(record) != keys or type(record['schema']) is not int
            or record['schema'] != 1 or record['botId'] != bot or record['purpose'] != purpose
            or record['socket'] != binding['socket'] or record['database'] != binding['database']
            or not isinstance(record['username'], str) or not isinstance(record['password'], str)):
        raise ValueError('credential record does not match the pilot')
    suffix = 'p' if purpose == 'panel' else 'r'
    if (not re.fullmatch(rf't4{re.escape(bot)}{suffix}[0-9a-f]{{12}}', record['username'])
            or not re.fullmatch(r'[0-9a-f]{64}', record['password'])
            or record['username'] == binding['username']):
        raise ValueError('invalid prepared database account')
    digest = hashlib.sha256(raw).hexdigest()
    if (not isinstance(receipt, dict) or set(receipt) != {'schema', 'credentialSha256'}
            or type(receipt['schema']) is not int or receipt['schema'] != 1
            or not isinstance(receipt['credentialSha256'], str)
            or not hmac.compare_digest(receipt['credentialSha256'], digest)):
        raise ValueError('credential receipt does not match')
    return record, (record_stamp, receipt_stamp, digest, hashlib.sha256(receipt_raw).hexdigest())
