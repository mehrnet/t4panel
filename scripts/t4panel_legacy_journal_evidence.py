#!/usr/bin/env python3
"""Authenticate a private Botsaz journal evidence file without executing it."""
import hashlib
import hmac
import json
import os
import re
import stat

from t4panel_legacy_inbox_auth import _validate
from t4panel_migration_fence import OPERATION
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_telegram_install_journal import HEX64
from t4panel_webhook_config import unique_fields

MAX_BYTES = 32 * 1024 * 1024
MAX_RECORDS = 100_000
UPDATE_KEY = re.compile(r'(?:[0-9]{1,20}|sha256-[a-f0-9]{32})\Z', re.ASCII)
FIELDS = {'schema', 'botId', 'operationId', 'epoch', 'generation', 'seal', 'journalDigest', 'spoolDigest',
          'inboxDigest', 'inboxProofTag', 'journalCaptureTag', 'records', 'sourceComplete',
          'executionDrained', 'safeToActivate', 'evidenceTag'}
RECORD_FIELDS = {'sequence', 'key', 'status', 'payloadSha256'}


def _read(root, bot, operation, owner):
    root = private_root(root, owner)
    if root.name != f'legacy-journal-evidence-{bot}-{operation}':
        raise ValueError('journal evidence directory does not match the operation')
    directory = os.open(root, DIR)
    try:
        parent = os.fstat(directory)
        if os.listdir(directory) != ['evidence.json']:
            raise ValueError('journal evidence is incomplete or has extra entries')
        fd = os.open('evidence.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_dev != parent.st_dev
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_BYTES):
                raise ValueError('unsafe or oversized journal evidence')
            with os.fdopen(fd, 'rb', closefd=False) as source:
                body = source.read(MAX_BYTES + 1)
            after = os.fstat(fd)
            before = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            current = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            if len(body) != info.st_size or before != current or os.listdir(directory) != ['evidence.json']:
                raise ValueError('journal evidence changed while reading')
            return body
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def _valid(data, bot, operation, epoch, generation):
    if (not isinstance(data, dict) or set(data) != FIELDS or type(data['schema']) is not int or data['schema'] != 1
            or data['botId'] != bot or data['operationId'] != operation or type(data['epoch']) is not int
            or data['epoch'] != epoch or data['generation'] != generation or not isinstance(data['seal'], str)
            or not OPERATION.fullmatch(data['seal']) or data['sourceComplete'] is not False
            or data['executionDrained'] != 'unknown' or data['safeToActivate'] is not False
            or not isinstance(data['records'], list) or len(data['records']) > MAX_RECORDS):
        raise ValueError('journal evidence identity or state is invalid')
    for field in ('journalDigest', 'spoolDigest', 'inboxDigest', 'inboxProofTag', 'journalCaptureTag', 'evidenceTag'):
        if not isinstance(data[field], str) or not HEX64.fullmatch(data[field]):
            raise ValueError('journal evidence digest is invalid')
    seen = set()
    for sequence, item in enumerate(data['records'], 1):
        if (not isinstance(item, dict) or set(item) != RECORD_FIELDS or type(item['sequence']) is not int
                or item['sequence'] != sequence or not isinstance(item['key'], str)
                or not UPDATE_KEY.fullmatch(item['key']) or item['key'] in seen
                or item['status'] not in ('accepted', 'executing', 'completed')
                or not isinstance(item['payloadSha256'], str) or not HEX64.fullmatch(item['payloadSha256'])):
            raise ValueError('journal evidence record is invalid')
        seen.add(item['key'])


def _tag(data, key):
    mac = hmac.new(key, digestmod=hashlib.sha256)
    fields = ['botsaz-webhook-evidence-v1', data['botId'], data['operationId'], str(data['epoch']),
              data['generation'], data['seal'], data['journalDigest'], data['spoolDigest'], data['inboxDigest'],
              data['inboxProofTag'], data['journalCaptureTag'], str(len(data['records'])), 'false', 'unknown', 'false']
    mac.update(('\n'.join(fields) + '\n').encode('ascii'))
    for item in data['records']:
        mac.update(f"{item['sequence']}\t{item['key']}\t{item['status']}\t{item['payloadSha256']}\n".encode('ascii'))
    return mac.hexdigest()


def verify(root, bot, operation, epoch, generation, key, *, owner=0):
    """Return authenticated source metadata; it never authorizes a retry."""
    if os.geteuid() != 0 or owner != 0:
        raise PermissionError('journal evidence verification requires root')
    _validate(bot, operation, epoch, key)
    if not isinstance(generation, str) or not OPERATION.fullmatch(generation):
        raise ValueError('invalid source generation')
    def reject_constant(_value):
        raise ValueError('invalid journal evidence JSON')
    data = json.loads(_read(root, bot, operation, owner).decode('utf-8'),
                      object_pairs_hook=unique_fields, parse_constant=reject_constant)
    _valid(data, bot, operation, epoch, generation)
    if not hmac.compare_digest(data['evidenceTag'], _tag(data, key)):
        raise ValueError('journal evidence authentication failed')
    return data
