#!/usr/bin/env python3
"""Offline source-runtime proof candidate; it does not prove complete fencing."""
import hashlib
import hmac
import json
import os
import re
import stat

from t4panel_migration_fence import _path, BOT, OPERATION
from t4panel_lifecycle import checked_bot
from t4panel_scheduler_control import control_lock
from t4panel_webhook_config import unique_fields

ZONE = re.compile(r'[a-z0-9][a-z0-9-]{0,62}\Z', re.ASCII)


def _read_fence(manager, bot, epoch, operation):
    descriptor = os.open(_path(manager, bot), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != manager.root_uid or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
            raise ValueError('unsafe migration fence')
        content = os.read(descriptor, 4097)
        record = json.loads(content, object_pairs_hook=unique_fields)
        expected = {'schema': 1, 'botId': bot, 'epoch': epoch, 'operation': operation}
        if (not isinstance(record, dict) or record != expected
                or type(record['schema']) is not int or type(record['epoch']) is not int):
            raise ValueError('migration fence does not match the operation')
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    directory = os.open(manager.state_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return hashlib.sha256(content).hexdigest()


def attest_source(manager, bot, source, target, epoch, operation, key):
    """Sign only a stopped and drained source with a matching persistent fence."""
    checked_bot(bot)
    if (not isinstance(bot, str) or not BOT.fullmatch(bot)
            or not isinstance(source, str) or not ZONE.fullmatch(source)
            or not isinstance(target, str) or not ZONE.fullmatch(target) or source == target
            or type(epoch) is not int or not 1 <= epoch <= 9_007_199_254_740_991
            or not isinstance(operation, str) or not OPERATION.fullmatch(operation)
            or not isinstance(key, bytes) or not 32 <= len(key) <= 64):
        raise ValueError('invalid migration attestation')
    with control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        lock = manager._operation_lock(bot, blocking=False)
        try:
            state = manager.state(bot)
            if state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled':
                raise RuntimeError('source is not stopped and fenced')
            with manager._wait_for_drain(bot, 0):
                evidence = _read_fence(manager, bot, epoch, operation)
                proof = {'bot': bot, 'source': source, 'target': target, 'epoch': epoch,
                         'operation': operation, 'kind': 'source_runtime_stopped', 'evidence': evidence}
                message = ['t4panel-ownership-proof-v1', bot, source, target, epoch, operation,
                           'source_runtime_stopped', evidence]
                encoded = json.dumps(message, ensure_ascii=False, separators=(',', ':')).encode()
                signature = hmac.new(key, encoded, hashlib.sha256).hexdigest()
                return {'proof': proof, 'signature': signature}
        finally:
            os.close(lock)
