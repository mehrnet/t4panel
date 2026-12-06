#!/usr/bin/env python3
"""Bind a finalized candidate Botsaz capture to an offline import tag."""
import hmac
import hashlib
import json
import os
import stat

from t4panel_legacy_inbox_auth import _tag, _validate
from t4panel_legacy_inbox_scan import scan
from t4panel_migration_fence import OPERATION
from t4panel_telegram_install_journal import HEX64
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_webhook_config import unique_fields


def _receipt(root, bot, operation, epoch, generation, owner):
    if not isinstance(generation, str) or not OPERATION.fullmatch(generation):
        raise ValueError('invalid legacy capture generation')
    root = private_root(root, owner)
    expected = f'legacy-inbox-{bot}-{operation}'
    if root.name != expected or sorted(os.listdir(root)) != ['capture.json', 'snapshot']:
        raise ValueError('legacy capture is incomplete or does not match the operation')
    directory = os.open(root, DIR)
    try:
        fd = os.open('capture.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
                raise ValueError('unsafe legacy capture receipt')
            record = json.loads(os.read(fd, 4097), object_pairs_hook=unique_fields)
        finally:
            os.close(fd)
    finally:
        os.close(directory)
    fields = {'botId', 'operationId', 'epoch', 'generation', 'snapshot', 'digest', 'pending', 'done', 'bytes',
              'sourceComplete', 'executionDrained', 'captureTag'}
    if (not isinstance(record, dict) or set(record) != fields or record['botId'] != bot
            or record['operationId'] != operation or type(record['epoch']) is not int or record['epoch'] != epoch
            or record['generation'] != generation
            or record['snapshot'] != expected + '/snapshot' or not isinstance(record['digest'], str)
            or not HEX64.fullmatch(record['digest']) or record['sourceComplete'] is not False
            or record['executionDrained'] != 'unknown'
            or not isinstance(record['captureTag'], str) or not HEX64.fullmatch(record['captureTag'])
            or any(type(record[name]) is not int or record[name] < 0 for name in ('pending', 'done', 'bytes'))):
        raise ValueError('legacy capture receipt does not match the requested operation')
    return root, record


def _capture_mac(record, key):
    values = ['botsaz-legacy-capture-v2', record['botId'], record['operationId'], str(record['epoch']), record['generation'],
              record['snapshot'], record['digest'], str(record['pending']), str(record['done']),
              str(record['bytes']), 'false', 'unknown', '']
    return hmac.new(key, '\n'.join(values).encode('ascii'), hashlib.sha256).hexdigest()


def sign_captured(bot, operation, epoch, generation, key, wrapper, *, owner=0):
    """Authenticate a finalized local copy; source completeness remains unproven."""
    _validate(bot, operation, epoch, key)
    root, record = _receipt(wrapper, bot, operation, epoch, generation, owner)
    if not hmac.compare_digest(record['captureTag'], _capture_mac(record, key)):
        raise ValueError('legacy capture receipt authentication failed')
    snapshot = scan(root / 'snapshot', owner)
    if (not hmac.compare_digest(record['digest'], snapshot['digest'])
            or record['pending'] != len(snapshot['pending'])
            or record['done'] != len(snapshot['done']) + len(snapshot['fallbackDone'])
            or record['bytes'] != snapshot['bytes']):
        raise ValueError('legacy capture content does not match its receipt')
    return {'botId': bot, 'operationId': operation, 'epoch': epoch, 'generation': generation,
            'digest': snapshot['digest'], 'tag': _tag(bot, operation, epoch, key, snapshot['digest']),
            'pending': len(snapshot['pending']), 'done': len(snapshot['done']) + len(snapshot['fallbackDone']),
            'sourceComplete': False, 'executionDrained': 'unknown', 'safeToActivate': False}
