#!/usr/bin/env python3
"""Persist and validate root-only point-in-time pilot config snapshots."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets

from t4panel_database_credential_record import stamp
from t4panel_database_registry_writer import open_file
from t4panel_pilot_config_snapshot import BOT, MAX_ATTRIBUTE_BYTES, MAX_ATTRIBUTES
from t4panel_pilot_php_config import MAX_BYTES
from t4panel_webhook_config import unique_fields

MAX_RECORD = 2 * 1024 * 1024
ID = re.compile(r'[0-9a-f]{32}')


def binary(value, maximum):
    if not isinstance(value, str) or len(value) > (maximum + 2) // 3 * 4:
        raise ValueError('invalid snapshot data')
    try:
        result = base64.b64decode(value, validate=True)
    except (ValueError, TypeError) as error:
        raise ValueError('invalid snapshot data') from error
    if len(result) > maximum or base64.b64encode(result).decode('ascii') != value:
        raise ValueError('invalid snapshot data')
    return result


def validate(value):
    fields = {'schema', 'botId', 'tree', 'source', 'uid', 'gid', 'mode', 'content', 'sha256', 'attributes'}
    if not isinstance(value, dict) or set(value) != fields or type(value['schema']) is not int:
        raise ValueError('invalid config snapshot')
    if value['schema'] != 1 or value['botId'] != BOT:
        raise ValueError('invalid config snapshot identity')
    tree, source = value['tree'], value['source']
    if (not isinstance(tree, list) or len(tree) != 2 or not isinstance(source, list) or len(source) != 5
            or any(type(item) is not int for item in tree + source)
            or tree[0] < 0 or tree[1] < 1 or source[0] < 0 or source[1] < 1):
        raise ValueError('invalid config snapshot identity')
    if (any(type(value[key]) is not int for key in ('uid', 'gid', 'mode'))
            or not 0 <= value['uid'] <= 2**32 - 1 or not 0 <= value['gid'] <= 2**32 - 1
            or not 0 <= value['mode'] <= 0o7777):
        raise ValueError('invalid config snapshot metadata')
    content = binary(value['content'], MAX_BYTES)
    if (not content or len(content) != source[2] or not isinstance(value['sha256'], str)
            or not re.fullmatch(r'[0-9a-f]{64}', value['sha256'])
            or not hmac.compare_digest(hashlib.sha256(content).hexdigest(), value['sha256'])):
        raise ValueError('invalid config snapshot content')
    attributes = value['attributes']
    if not isinstance(attributes, list) or len(attributes) > MAX_ATTRIBUTES:
        raise ValueError('invalid config snapshot attributes')
    names, total = [], 0
    for attribute in attributes:
        if not isinstance(attribute, dict) or set(attribute) != {'name', 'value'}:
            raise ValueError('invalid config snapshot attribute')
        name, data = binary(attribute['name'], 255), binary(attribute['value'], MAX_ATTRIBUTE_BYTES)
        if not name or b'\0' in name:
            raise ValueError('invalid config snapshot attribute')
        names.append(name)
        total += len(name) + len(data)
    if names != sorted(set(names)) or total > MAX_ATTRIBUTE_BYTES:
        raise ValueError('invalid config snapshot attributes')
    return value


def read(parent, name, limit):
    descriptor, before = open_file(parent, name, 0, 0o600)
    try:
        if not 0 < before.st_size <= limit:
            raise ValueError('invalid snapshot file size')
        with os.fdopen(descriptor, 'rb', closefd=False) as source:
            raw = source.read(limit + 1)
        if (len(raw) != before.st_size or stamp(before) != stamp(os.fstat(descriptor))
                or stamp(before) != stamp(os.stat(name, dir_fd=parent, follow_symlinks=False))):
            raise ValueError('snapshot file changed while reading')
        return raw
    finally:
        os.close(descriptor)


def names(token):
    if not isinstance(token, str) or not ID.fullmatch(token):
        raise ValueError('invalid snapshot ID')
    return f'{BOT}.config.{token}.json', f'{BOT}.config.{token}.ready'


def create(parent, value, write_new, confirm):
    raw = (json.dumps(validate(value), separators=(',', ':')) + '\n').encode()
    if len(raw) > MAX_RECORD:
        raise ValueError('config snapshot is too large')
    token = secrets.token_hex(16)
    record, receipt = names(token)
    confirm()
    write_new(parent, record, raw)
    confirm()
    seal = {'schema': 1, 'snapshotId': token, 'sha256': hashlib.sha256(raw).hexdigest()}
    write_new(parent, receipt, (json.dumps(seal, separators=(',', ':')) + '\n').encode())
    confirm()
    return token


def load(parent, token):
    record, receipt = names(token)
    raw = read(parent, record, MAX_RECORD)
    seal = json.loads(read(parent, receipt, 4096), object_pairs_hook=unique_fields)
    if (not isinstance(seal, dict) or set(seal) != {'schema', 'snapshotId', 'sha256'}
            or type(seal['schema']) is not int or seal['schema'] != 1 or seal['snapshotId'] != token
            or not isinstance(seal['sha256'], str)
            or not hmac.compare_digest(seal['sha256'], hashlib.sha256(raw).hexdigest())):
        raise ValueError('config snapshot receipt mismatch')
    return validate(json.loads(raw, object_pairs_hook=unique_fields))
