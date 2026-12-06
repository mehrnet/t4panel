#!/usr/bin/env python3
"""Observe an offline Telegram install without authorizing activation or retry."""
import hmac
import os
import stat

import t4panel_telegram_install_journal as journal
import t4panel_telegram_install_paths as paths
from t4panel_telegram_state_install import _identity_tag, _validate
from t4panel_telegram_state_tls import _lock


def _match(record, operation, epoch, tag, identity, uid, gid):
    if (record is None or record['operationId'] != operation or record['epoch'] != epoch
            or record['serviceUid'] != uid or record['serviceGid'] != gid
            or not hmac.compare_digest(record['tag'], tag)
            or not hmac.compare_digest(record['identityTag'], identity)):
        raise ValueError('Telegram installation identity does not match the journal')


def _position(directory, name, record):
    try:
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return 'missing'
    expected = ((info.st_dev, info.st_ino) == (record['treeDevice'], record['treeInode'])
                and (info.st_uid, info.st_gid) == (record['serviceUid'], record['serviceGid'])
                and stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700)
    return 'expected' if expected else 'other'


def _stage(staging, bot, operation, record, owner):
    try:
        directory = paths.open_stage_directory(staging, bot, operation, owner)
    except FileNotFoundError:
        return 'missing'
    try:
        return _position(directory, 'tree', record)
    finally:
        os.close(directory)


def inspect(bot, token, operation, epoch, key, tag, staging, journals, target, *, service_uid, service_gid, owner=0):
    """Return point-in-time inode observations; never mutate the installation or release fences."""
    _validate(bot, token, operation, epoch, key, tag, service_uid, service_gid, owner)
    secret = token.split(':', 1)[1]
    if any(secret in str(root) for root in (staging, journals, target)):
        raise ValueError('invalid Telegram installation path')
    try:
        staging, journals = paths.private_root(staging, owner), paths.private_root(journals, owner)
        lock = _lock(journals, bot, owner)
        try:
            record = journal.read(journals, bot, owner)
            identity = _identity_tag(bot, token, operation, epoch, key)
            _match(record, operation, epoch, tag, identity, service_uid, service_gid)
            root, target_fd = paths.target_root(target, service_uid, service_gid, owner)
            try:
                info = paths.check_target(target_fd, root, service_uid, service_gid, owner)
                if (info.st_dev, info.st_ino) != (record['targetDevice'], record['targetInode']):
                    raise ValueError('Telegram target root differs from the journal')
                return {'botId': bot, 'operationId': operation, 'phase': record['phase'],
                        'stagingTree': _stage(staging, bot, operation, record, owner),
                        'targetTree': _position(target_fd, token, record),
                        'executionDrained': 'unknown', 'safeToActivate': False}
            finally:
                os.close(target_fd)
        finally:
            os.close(lock)
    except OSError:
        raise OSError('Telegram installation observation failed') from None
