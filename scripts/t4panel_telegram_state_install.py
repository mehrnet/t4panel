#!/usr/bin/env python3
"""Offline target state publication; never starts or fences a Bot API service."""
import hashlib
import hmac
import os
from pathlib import Path
import stat

import t4panel_telegram_install_journal as journal
import t4panel_telegram_install_paths as paths
from t4panel_telegram_state_snapshot import _key, restore_staged
from t4panel_telegram_state_tls import _lock


def _validate(bot, token, operation, epoch, key, tag, uid, gid, owner):
    _key(bot, token, operation, key)
    if (os.geteuid() != 0 or owner != 0 or type(epoch) is not int or not 1 <= epoch <= 9_007_199_254_740_991
            or type(uid) is not int or not 1 <= uid <= 4294967294
            or type(gid) is not int or not 1 <= gid <= 4294967294
            or not isinstance(tag, str) or not journal.HEX64.fullmatch(tag)):
        raise ValueError('invalid Telegram installation configuration')


def _roots(archive, staging, journals, target, token, owner):
    archive = Path(archive)
    secret = token.split(':', 1)[1]
    roots = (archive.parent, Path(staging), Path(journals), Path(target))
    if any(secret in str(root) for root in roots):
        raise ValueError('invalid Telegram installation path')
    private = tuple(paths.private_root(root, owner) for root in roots[:3])
    destination = roots[3]
    if not destination.is_absolute() or os.path.realpath(destination) != str(destination):
        raise ValueError('invalid Telegram target path')
    for root in private:
        common = os.path.commonpath((root, destination))
        if common in (str(root), str(destination)):
            raise ValueError('Telegram target and private directories overlap')
    return archive, private[1], private[2], destination


def _target_absent(fd, token):
    try:
        os.stat(token, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise FileExistsError('Telegram target already exists')


def _identity_tag(bot, token, operation, epoch, key):
    message = b't4panel-telegram-install-identity-v1\0' + str(epoch).encode('ascii')
    return hmac.new(_key(bot, token, operation, key), message, hashlib.sha256).hexdigest()


def _prepared(bot, operation, epoch, tag, identity, uid, gid, target, tree):
    return {'schema': 1, 'botId': bot, 'operationId': operation, 'epoch': epoch, 'tag': tag,
            'identityTag': identity, 'phase': 'prepared',
            'serviceUid': uid, 'serviceGid': gid, 'targetDevice': target.st_dev, 'targetInode': target.st_ino,
            'treeDevice': tree.st_dev, 'treeInode': tree.st_ino}


def _publish(source, target, root, token, record, journals, owner):
    paths.check_target(target, root, record['serviceUid'], record['serviceGid'], owner)
    named = os.stat('tree', dir_fd=source, follow_symlinks=False)
    if (not stat.S_ISDIR(named.st_mode) or (named.st_dev, named.st_ino) != (record['treeDevice'], record['treeInode'])
            or (named.st_uid, named.st_gid) != (record['serviceUid'], record['serviceGid'])):
        raise ValueError('Telegram staging tree changed')
    try:
        paths.publish_new(source, target, token)
        installed = os.stat(token, dir_fd=target, follow_symlinks=False)
        if (installed.st_dev, installed.st_ino) != (record['treeDevice'], record['treeInode']):
            raise ValueError('Telegram target identity changed')
        os.fsync(source)
        os.fsync(target)
        paths.check_target(target, root, record['serviceUid'], record['serviceGid'], owner)
        journal.write(journals, record['botId'], owner, dict(record, phase='installed'), initial=False)
    except Exception:
        raise RuntimeError('Telegram publication outcome is uncertain; inspect the journal and target') from None


def _install(bot, token, operation, epoch, key, tag, archive, staging, journals, target, uid, gid, owner):
    archive, staging, journals, target = _roots(archive, staging, journals, target, token, owner)
    lock = _lock(journals, bot, owner)
    target_fd = source_fd = None
    try:
        if journal.read(journals, bot, owner) is not None:
            raise FileExistsError('Telegram installation already has a journal')
        target, target_fd = paths.target_root(target, uid, gid, owner)
        _target_absent(target_fd, token)
        if os.stat(staging).st_dev != os.fstat(target_fd).st_dev:
            raise ValueError('Telegram staging and target must share a filesystem')
        destination = staging / f'telegram-state-{bot}-{operation}'
        restore_staged(bot, token, operation, key, tag, archive, destination, owner=owner,
                       service_uid=uid, service_gid=gid)
        source_fd, tree = paths.open_staged(staging, bot, operation, uid, gid, owner)
        identity = _identity_tag(bot, token, operation, epoch, key)
        record = _prepared(bot, operation, epoch, tag, identity, uid, gid, os.fstat(target_fd), tree)
        journal.write(journals, bot, owner, record, initial=True)
        _publish(source_fd, target_fd, target, token, record, journals, owner)
        return {'botId': bot, 'operationId': operation, 'epoch': epoch, 'installed': True}
    finally:
        if source_fd is not None:
            os.close(source_fd)
        if target_fd is not None:
            os.close(target_fd)
        os.close(lock)


def install(bot, token, operation, epoch, key, tag, archive, staging, journals, target, *,
            service_uid, service_gid, owner=0):
    """Publish a verified tree only after callers independently fence both services.

    This offline helper does not establish Telegram ownership or start a bot.
    A prepared journal after interruption is deliberately not auto-replayed.
    """
    _validate(bot, token, operation, epoch, key, tag, service_uid, service_gid, owner)
    try:
        return _install(bot, token, operation, epoch, key, tag, archive, staging, journals, target,
                        service_uid, service_gid, owner)
    except OSError:
        raise OSError('Telegram installation failed; inspect the private journal and target') from None
