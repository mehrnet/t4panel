#!/usr/bin/env python3
"""Validate and authenticate a bot-scoped offline SQL write journal snapshot."""
import hashlib
import hmac
import json
import re

from t4panel_backup_transfer_auth import identity
from t4panel_webhook_config import unique_fields

MAX_RECORDS = 512
MAX_BYTES = 512 * 1024
OPERATION = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)
DIGEST = re.compile(r'[0-9a-fA-F]{64}\Z', re.ASCII)
TAG = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
DOMAIN = b't4panel-write-journal-transfer-v1\x00'
FIELDS = {'schema', 'botId', 'source', 'target', 'epoch', 'operationId', 'records', 'tag'}
RECORD_FIELDS = {'schema', 'botId', 'operationId', 'digest', 'status', 'affectedRows'}


def encoded(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode('ascii')


def record(value, bot):
    if (not isinstance(value, dict) or set(value) != RECORD_FIELDS
            or type(value['schema']) is not int or value['schema'] != 1 or value['botId'] != bot
            or not isinstance(value['operationId'], str) or not OPERATION.fullmatch(value['operationId'])
            or not isinstance(value['digest'], str) or not DIGEST.fullmatch(value['digest'])
            or value['status'] not in ('unconfirmed', 'completed', 'indeterminate')):
        raise ValueError('invalid write journal record')
    affected = value['affectedRows']
    if value['status'] == 'completed':
        if type(affected) is not int or not 0 <= affected <= 18_446_744_073_709_551_615:
            raise ValueError('invalid completed write outcome')
    elif affected is not None:
        raise ValueError('invalid unconfirmed write outcome')
    return value


def tag(body, key):
    return hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()


def build(bot, source, target, epoch, operation, key, records):
    identity(bot, source, target, epoch, operation, key)
    body = {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
            'operationId': operation, 'records': records}
    body['tag'] = tag(body, key)
    return validate(body, bot, source, target, epoch, operation, key)


def validate(value, bot, source, target, epoch, operation, key):
    identity(bot, source, target, epoch, operation, key)
    if (not isinstance(value, dict) or set(value) != FIELDS or type(value['schema']) is not int
            or value['schema'] != 1 or value['botId'] != bot or value['source'] != source
            or value['target'] != target or type(value['epoch']) is not int or value['epoch'] != epoch
            or value['operationId'] != operation or not isinstance(value['records'], list)
            or len(value['records']) > MAX_RECORDS or not isinstance(value['tag'], str)
            or not TAG.fullmatch(value['tag'])):
        raise ValueError('invalid write journal snapshot')
    ids = [record(entry, bot)['operationId'] for entry in value['records']]
    if ids != sorted(set(ids)):
        raise ValueError('unsorted or duplicate write journal records')
    body = {name: item for name, item in value.items() if name != 'tag'}
    if not hmac.compare_digest(value['tag'], tag(body, key)) or len(encoded(value)) > MAX_BYTES:
        raise ValueError('write journal snapshot authentication failed')
    return value


def decode(data, bot, source, target, epoch, operation, key):
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise ValueError('write journal snapshot exceeds size limit')
    value = json.loads(data, object_pairs_hook=unique_fields)
    return validate(value, bot, source, target, epoch, operation, key)
