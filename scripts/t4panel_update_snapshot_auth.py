#!/usr/bin/env python3
"""Authenticate offline inbox snapshots using a separately provisioned key."""
import hashlib
import hmac
import json
import re

from t4panel_update_restore import inspect, restore

TRANSFER = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)
TAG = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
DOMAIN = b't4panel-update-snapshot-v1\x00'


def signature(bot, snapshot, transfer_id, key, *, owner=0):
    if (not isinstance(transfer_id, str) or not TRANSFER.fullmatch(transfer_id)
            or not isinstance(key, bytes) or not 32 <= len(key) <= 4096):
        raise ValueError('invalid update snapshot authentication parameters')
    manifest, token = inspect(bot, snapshot, owner=owner)
    content = json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode('utf-8')
    mac = hmac.new(key, DOMAIN + bot.encode('ascii') + b'\x00' + transfer_id.encode('ascii')
                   + b'\x00' + token.encode('ascii') + b'\x00' + content, hashlib.sha256)
    return mac.hexdigest()


def authenticate(bot, snapshot, transfer_id, key, tag, *, owner=0):
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        raise ValueError('invalid update snapshot authentication tag')
    expected = signature(bot, snapshot, transfer_id, key, owner=owner)
    if not hmac.compare_digest(expected, tag):
        raise ValueError('update snapshot authentication failed')


def restore_authenticated(bot, snapshot, destination, manager, transfer_id, key, tag, *, timeout=0):
    authenticate(bot, snapshot, transfer_id, key, tag, owner=manager.root_uid)
    return restore(bot, snapshot, destination, manager, timeout=timeout)
