#!/usr/bin/env python3
"""Authenticate a private offline backup and bind it to a handoff operation."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat

import t4panel_backup_auth as backup_auth
from t4panel_backup_manifest import BOT, HASH
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_webhook_config import unique_fields

ZONE = re.compile(r'[a-z0-9][a-z0-9-]{0,62}\Z', re.ASCII)
OPERATION = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)
FIELDS = {'schema', 'botId', 'source', 'target', 'epoch', 'operationId', 'backupTag', 'transferTag'}


def identity(bot, source, target, epoch, operation, key):
    if (os.geteuid() != 0 or not isinstance(bot, str) or not BOT.fullmatch(bot)
            or not isinstance(source, str) or not ZONE.fullmatch(source)
            or not isinstance(target, str) or not ZONE.fullmatch(target) or source == target
            or type(epoch) is not int or not 1 <= epoch <= 9007199254740991
            or not isinstance(operation, str) or not OPERATION.fullmatch(operation)
            or not isinstance(key, bytes) or not 32 <= len(key) <= 64):
        raise ValueError('invalid backup transfer identity')


def transfer_tag(bot, source, target, epoch, operation, backup_tag, key):
    identity(bot, source, target, epoch, operation, key)
    if not isinstance(backup_tag, str) or not HASH.fullmatch(backup_tag):
        raise ValueError('invalid backup authentication tag')
    values = ['t4panel-backup-transfer-v1', bot, source, target, epoch, operation, backup_tag]
    content = json.dumps(values, separators=(',', ':')).encode('ascii')
    return hmac.new(key, content, hashlib.sha256).hexdigest()


def header(bot, source, target, epoch, operation, backup_tag, key):
    return {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
            'operationId': operation, 'backupTag': backup_tag,
            'transferTag': transfer_tag(bot, source, target, epoch, operation, backup_tag, key)}


def validate(value, bot, source, target, epoch, operation, key):
    if (not isinstance(value, dict) or set(value) != FIELDS or type(value['schema']) is not int
            or value['schema'] != 1 or value['botId'] != bot or value['source'] != source
            or value['target'] != target or type(value['epoch']) is not int or value['epoch'] != epoch
            or value['operationId'] != operation or not isinstance(value['transferTag'], str)
            or not HASH.fullmatch(value['transferTag'])):
        raise ValueError('invalid backup transfer header')
    expected = transfer_tag(bot, source, target, epoch, operation, value['backupTag'], key)
    if not hmac.compare_digest(value['transferTag'], expected):
        raise ValueError('backup transfer header authentication failed')
    return value


def _file(directory, name, device, limit):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_dev != device
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or not 0 < info.st_size <= limit):
            raise ValueError('unsafe backup file')
        return fd, info
    except BaseException:
        os.close(fd)
        raise


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


def read_receipt(bundle, bot, *, transferred=False):
    """Read the original receipt from a complete, private bundle."""
    root = private_root(Path(bundle), 0)
    expected = ['backup.tar.gz', 'receipt.json', 'transfer.json'] if transferred else ['backup.tar.gz', 'receipt.json']
    if sorted(os.listdir(root)) != expected:
        raise ValueError('backup bundle is incomplete or has extra entries')
    directory = os.open(root, DIR)
    try:
        device = os.fstat(directory).st_dev
        fd, before = _file(directory, 'receipt.json', device, 4096)
        try:
            content = os.read(fd, 4097)
            if len(content) != before.st_size or _signature(os.fstat(fd)) != _signature(before):
                raise ValueError('backup receipt changed while reading')
        finally:
            os.close(fd)
        receipt = json.loads(content, object_pairs_hook=unique_fields)
        if (not isinstance(receipt, dict) or set(receipt) != {'schema', 'botId', 'algorithm', 'tag'}
                or type(receipt['schema']) is not int or receipt['schema'] != 1 or receipt['botId'] != bot
                or receipt['algorithm'] != 'hmac-sha256' or not isinstance(receipt['tag'], str)
                or not HASH.fullmatch(receipt['tag'])):
            raise ValueError('invalid backup receipt')
        return receipt['tag']
    finally:
        os.close(directory)


def verify_bundle(bundle, bot, key, *, transferred=False):
    """Verify the complete original backup receipt and the current archive bytes."""
    tag = read_receipt(bundle, bot, transferred=transferred)
    root = private_root(Path(bundle), 0)
    directory = os.open(root, DIR)
    try:
        fd, before = _file(directory, 'backup.tar.gz', os.fstat(directory).st_dev, backup_auth.MAX_ARCHIVE)
        with os.fdopen(fd, 'rb') as archive:
            backup_auth.authenticate(archive, bot, key, tag)
            if _signature(os.fstat(archive.fileno())) != _signature(before):
                raise ValueError('backup archive changed while reading')
        return tag
    finally:
        os.close(directory)
