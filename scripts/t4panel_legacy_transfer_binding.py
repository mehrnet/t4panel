#!/usr/bin/env python3
"""Bind a legacy evidence bundle to its source and target zones."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import stat

from t4panel_legacy_inbox_auth import _validate
from t4panel_legacy_transfer_manifest import MAX_HEADER, validate as validate_manifest
from t4panel_migration_attestation import ZONE
from t4panel_migration_fence import OPERATION
from t4panel_telegram_install_journal import HEX64
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_webhook_config import unique_fields

MAX_ENVELOPE = MAX_HEADER + 8192
FIELDS = {'schema', 'botId', 'operationId', 'epoch', 'generation', 'source', 'target',
          'manifest', 'inboxDigest', 'evidenceTag', 'tag'}


def identity(bot, operation, epoch, generation, source, target, key):
    _validate(bot, operation, epoch, key)
    if (not isinstance(generation, str) or not OPERATION.fullmatch(generation)
            or not isinstance(source, str) or not ZONE.fullmatch(source)
            or not isinstance(target, str) or not ZONE.fullmatch(target) or source == target):
        raise ValueError('invalid legacy transfer zone identity')


def tag(value, key):
    manifest = json.dumps(value['manifest'], sort_keys=True, separators=(',', ':')).encode('ascii')
    fields = ['t4panel-legacy-zone-transfer-v1', value['botId'], value['operationId'], value['epoch'],
              value['generation'], value['source'], value['target'], hashlib.sha256(manifest).hexdigest(),
              value['inboxDigest'], value['evidenceTag']]
    content = json.dumps(fields, separators=(',', ':')).encode('ascii')
    return hmac.new(key, content, hashlib.sha256).hexdigest()


def build(bot, operation, epoch, generation, source, target, key, verified):
    identity(bot, operation, epoch, generation, source, target, key)
    signed, evidence, manifest = verified
    result = {'schema': 1, 'botId': bot, 'operationId': operation, 'epoch': epoch, 'generation': generation,
              'source': source, 'target': target, 'manifest': manifest,
              'inboxDigest': signed['digest'], 'evidenceTag': evidence['evidenceTag']}
    result['tag'] = tag(result, key)
    return validate(result, bot, operation, epoch, generation, source, target, key)


def validate(value, bot, operation, epoch, generation, source, target, key):
    identity(bot, operation, epoch, generation, source, target, key)
    if (not isinstance(value, dict) or set(value) != FIELDS or type(value['schema']) is not int
            or value['schema'] != 1 or value['botId'] != bot or value['operationId'] != operation
            or type(value['epoch']) is not int or value['epoch'] != epoch or value['generation'] != generation
            or value['source'] != source or value['target'] != target
            or any(not isinstance(value[name], str) or not HEX64.fullmatch(value[name])
                   for name in ('inboxDigest', 'evidenceTag', 'tag'))):
        raise ValueError('invalid legacy transfer binding')
    validate_manifest(value['manifest'], bot, operation, epoch, generation)
    if not hmac.compare_digest(value['tag'], tag(value, key)):
        raise ValueError('legacy transfer binding authentication failed')
    return value


def read(tree, bot, operation, epoch, generation, source, target, key, owner=0):
    root = private_root(Path(tree), owner)
    directory = os.open(root, DIR)
    try:
        fd = os.open('transfer.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                     dir_fd=directory)
        try:
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_uid != owner or before.st_nlink != 1
                    or stat.S_IMODE(before.st_mode) != 0o600 or before.st_dev != os.fstat(directory).st_dev
                    or not 0 < before.st_size <= MAX_ENVELOPE):
                raise ValueError('unsafe legacy transfer binding')
            with os.fdopen(fd, 'rb', closefd=False) as handle:
                content = handle.read(MAX_ENVELOPE + 1)
            after = os.fstat(fd)
            current = os.stat('transfer.json', dir_fd=directory, follow_symlinks=False)
            if (len(content) != before.st_size or before.st_mtime_ns != after.st_mtime_ns
                    or before.st_ctime_ns != after.st_ctime_ns
                    or (before.st_dev, before.st_ino) != (current.st_dev, current.st_ino)):
                raise ValueError('legacy transfer binding changed')
        finally:
            os.close(fd)
    finally:
        os.close(directory)
    value = json.loads(content, object_pairs_hook=unique_fields)
    return validate(value, bot, operation, epoch, generation, source, target, key)
