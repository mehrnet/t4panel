#!/usr/bin/env python3
"""Bind an offline whole-bot backup to its retained SQL write outcomes."""
import hashlib
import hmac
import json

import t4panel_backup_transfer as backup
import t4panel_backup_transfer_auth as backup_auth
import t4panel_write_transfer_format as journal
from t4panel_webhook_config import unique_fields

DOMAIN = b't4panel-recovery-pair-v1\x00'
MAX_RECEIPT = 4096
FIELDS = {'schema', 'botId', 'source', 'target', 'epoch', 'operationId', 'backupTag', 'journalSha256', 'tag'}


def signature(body, key):
    return hmac.new(key, DOMAIN + journal.encoded(body), hashlib.sha256).hexdigest()


def make(bundle, snapshot, bot, source, target, epoch, operation, key):
    """Authenticate both source components; the caller must keep all writers fenced."""
    journal.decode(snapshot, bot, source, target, epoch, operation, key)
    tag = backup_auth.verify_bundle(bundle, bot, key)
    body = {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
            'operationId': operation, 'backupTag': tag, 'journalSha256': hashlib.sha256(snapshot).hexdigest()}
    body['tag'] = signature(body, key)
    return journal.encoded(body)


def validate(bundle, snapshot, receipt, bot, source, target, epoch, operation, key):
    """Verify received bytes without asserting source freshness or permitting activation."""
    if not isinstance(receipt, bytes) or len(receipt) > MAX_RECEIPT:
        raise ValueError('invalid recovery set receipt size')
    value = json.loads(receipt, object_pairs_hook=unique_fields)
    if (not isinstance(value, dict) or set(value) != FIELDS or type(value['schema']) is not int
            or value['schema'] != 1 or value['botId'] != bot or value['source'] != source
            or value['target'] != target or type(value['epoch']) is not int or value['epoch'] != epoch
            or value['operationId'] != operation or not isinstance(value['backupTag'], str)
            or not isinstance(value['journalSha256'], str) or not isinstance(value['tag'], str)
            or not journal.TAG.fullmatch(value['backupTag']) or not journal.TAG.fullmatch(value['journalSha256'])
            or not journal.TAG.fullmatch(value['tag'])):
        raise ValueError('invalid recovery set receipt')
    journal.decode(snapshot, bot, source, target, epoch, operation, key)
    body = {name: item for name, item in value.items() if name != 'tag'}
    if (not hmac.compare_digest(value['tag'], signature(body, key))
            or not hmac.compare_digest(value['journalSha256'], hashlib.sha256(snapshot).hexdigest())):
        raise ValueError('recovery set authentication failed')
    actual_backup = backup._received(bundle, bot, source, target, epoch, operation, key)
    if not hmac.compare_digest(value['backupTag'], actual_backup):
        raise ValueError('recovery set authentication failed')
    return {'botId': bot, 'operationId': operation, 'verified': True, 'safeToActivate': False}
