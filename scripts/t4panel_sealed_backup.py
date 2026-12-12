#!/usr/bin/env python3
"""Encrypt and recover a stopped test-bot set without activating it."""
import os
from pathlib import Path
import tempfile

import t4panel_backup_auth as auth
import t4panel_sealed_backup_auth as checked
import t4panel_sealed_backup_crypto as crypto
import t4panel_sealed_backup_frame as frame
import t4panel_sealed_backup_storage as storage
from t4panel_lifecycle import checked_bot
from t4panel_stopped_backup_set import OPERATION
from t4panel_telegram_install_paths import DIR, private_root, publish_new


def parameters(bot, operation, key_path, destination, suffix):
    checked_bot(bot)
    if not isinstance(operation, str) or not OPERATION.fullmatch(operation):
        raise ValueError('invalid backup operation')
    key_path, destination = Path(key_path), Path(destination)
    if not key_path.is_absolute() or not destination.is_absolute():
        raise ValueError('backup paths must be absolute')
    private_root(key_path.parent, 0)
    parent = private_root(destination.parent, 0)
    if destination.name != f'{bot}-{operation}{suffix}' or os.path.lexists(destination):
        raise ValueError('invalid or existing backup destination')
    return auth.read_key(key_path), parent


def _output(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    return os.fdopen(fd, 'wb')


def _tree(stage, source, bot, check):
    target = stage / 'tree'
    target.mkdir(mode=0o700)
    with source.open('rb') as incoming:
        frame.unpack(incoming, target, bot, check)
    return target


def seal(source, destination, bot, operation, key_path, recipient):
    if os.geteuid() != 0:
        raise PermissionError('root is required')
    key, parent = parameters(bot, operation, key_path, destination, '.age')
    source = private_root(Path(source), 0)
    if parent == source or source in parent.parents:
        raise ValueError('destination must be outside the backup set')
    required = storage.set_size(source, bot) * 3
    with storage.slot(parent, required) as (parent_fd, check):
        with tempfile.TemporaryDirectory(prefix='.sealed-backup-', dir=parent) as temporary:
            stage = Path(temporary)
            framed = stage / 'frame'
            with _output(framed) as output:
                frame.pack(source, bot, output, check)
            tree = _tree(stage, framed, bot, check)
            result = checked.verify(tree, bot, operation, key)
            check()
            encrypted = stage / 'sealed.age'
            crypto.run(framed, encrypted, recipient=recipient)
            check()
            stage_fd = os.open(stage, DIR)
            try:
                os.link('sealed.age', Path(destination).name, src_dir_fd=stage_fd, dst_dir_fd=parent_fd,
                        follow_symlinks=False)
            finally:
                os.close(stage_fd)
            try:
                os.fsync(parent_fd)
            except OSError as error:
                raise OSError('encrypted backup published but durability is unknown') from error
    return {'botId': bot, 'operationId': operation, 'encrypted': True, 'verified': result['verified'],
            'telegramStateIncluded': False, 'safeToActivate': False}


def unseal(source, destination, bot, operation, key_path, identity_path):
    if os.geteuid() != 0:
        raise PermissionError('root is required')
    key, parent = parameters(bot, operation, key_path, destination, '')
    source = Path(source)
    if not source.is_absolute():
        raise ValueError('encrypted backup path must be absolute')
    required = storage.encrypted_size(source, crypto.MAX_CIPHER) * 2
    identity_fd = crypto.identity(identity_path)
    try:
        with storage.slot(parent, required) as (parent_fd, check):
            with tempfile.TemporaryDirectory(prefix='.sealed-backup-', dir=parent) as temporary:
                stage = Path(temporary)
                framed = stage / 'frame'
                crypto.run(source, framed, identity_fd=identity_fd)
                check()
                tree = _tree(stage, framed, bot, check)
                result = checked.verify(tree, bot, operation, key)
                check()
                stage_fd = os.open(stage, DIR)
                try:
                    publish_new(stage_fd, parent_fd, Path(destination).name)
                finally:
                    os.close(stage_fd)
                try:
                    os.fsync(parent_fd)
                except OSError as error:
                    raise OSError('recovered set published but durability is unknown') from error
    finally:
        os.close(identity_fd)
    return {'botId': bot, 'operationId': operation, 'recovered': True, 'verified': result['verified'],
            'telegramStateIncluded': False, 'safeToActivate': False}
