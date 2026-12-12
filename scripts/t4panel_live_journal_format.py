#!/usr/bin/env python3
"""Authenticate a point-in-time, bot-scoped write-journal observation."""
import hashlib
import hmac
import json
import os
import time

from t4panel_backup_transfer_auth import ZONE, OPERATION
from t4panel_live_recovery import APPROVED
from t4panel_webhook_config import unique_fields
from t4panel_write_transfer_format import MAX_BYTES, MAX_RECORDS, TAG, encoded, record

DOMAIN = b't4panel-live-journal-snapshot-v1\x00'
FIELDS = {'schema', 'botId', 'zone', 'snapshotId', 'capturedAt', 'records', 'tag'}


def identity(bot, zone, snapshot, key):
    if (os.geteuid() != 0 or bot not in APPROVED or not isinstance(zone, str) or not ZONE.fullmatch(zone)
            or not isinstance(snapshot, str) or not OPERATION.fullmatch(snapshot)
            or not isinstance(key, bytes) or not 32 <= len(key) <= 64):
        raise ValueError('invalid live journal snapshot identity')


def build(bot, zone, snapshot, key, records):
    identity(bot, zone, snapshot, key)
    body = {'schema': 1, 'botId': bot, 'zone': zone, 'snapshotId': snapshot,
            'capturedAt': int(time.time()), 'records': records}
    value = {**body, 'tag': hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()}
    data = encoded(value)
    verify(data, bot, zone, snapshot, key)
    return data


def verify(data, bot, zone, snapshot, key):
    identity(bot, zone, snapshot, key)
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
        raise ValueError('invalid live journal snapshot size')
    value = json.loads(data, object_pairs_hook=unique_fields)
    if (not isinstance(value, dict) or set(value) != FIELDS or type(value['schema']) is not int
            or value['schema'] != 1 or value['botId'] != bot or value['zone'] != zone
            or value['snapshotId'] != snapshot or type(value['capturedAt']) is not int
            or not 0 <= value['capturedAt'] <= 9007199254740991 or not isinstance(value['records'], list)
            or len(value['records']) > MAX_RECORDS or not isinstance(value['tag'], str)
            or not TAG.fullmatch(value['tag']) or encoded(value) != data):
        raise ValueError('invalid live journal snapshot')
    ids = [record(entry, bot)['operationId'] for entry in value['records']]
    if ids != sorted(set(ids)):
        raise ValueError('invalid live journal record ordering')
    body = {name: item for name, item in value.items() if name != 'tag'}
    if not hmac.compare_digest(value['tag'], hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()):
        raise ValueError('live journal snapshot authentication failed')
    return value
