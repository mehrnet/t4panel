#!/usr/bin/env python3
"""Capture a fenced offline backup and write journal under the agent lock."""
import hmac
import os
from pathlib import Path
import secrets
import shutil
from contextlib import nullcontext

import t4panel_backup_bundle as backup
import t4panel_recovery_pair as pair
import t4panel_write_transfer_format as wire
from t4panel_backup_restore import sync_directory
from t4panel_backup_transfer_auth import _file, _signature
from t4panel_backup_transfer_command import read_key
from t4panel_recovery_pair_tls import write_file
from t4panel_telegram_install_paths import DIR, private_root, publish_new
from t4panel_write_transfer_io import Journal


def read_input(directory, name, limit):
    descriptor, before = _file(directory, name, os.fstat(directory).st_dev, limit)
    try:
        data = os.read(descriptor, limit + 1)
        if len(data) != before.st_size or _signature(os.fstat(descriptor)) != _signature(before):
            raise ValueError('capture changed while reading')
        return data
    finally:
        os.close(descriptor)


def verify_capture(path, bot, source, target, epoch, operation, key):
    root = private_root(Path(path), 0)
    descriptor = os.open(root, DIR)
    try:
        if sorted(os.listdir(descriptor)) != ['backup', 'journal.json', 'pair.json']:
            raise ValueError('incomplete recovery capture')
        snapshot = read_input(descriptor, 'journal.json', wire.MAX_BYTES)
        receipt = read_input(descriptor, 'pair.json', pair.MAX_RECEIPT)
        expected = pair.make(root / 'backup', snapshot, bot, source, target, epoch, operation, key)
        if not hmac.compare_digest(receipt, expected):
            raise ValueError('recovery capture authentication failed')
        return snapshot, receipt
    finally:
        os.close(descriptor)


def publish(stage, parent, destination):
    source = os.open(stage, DIR)
    try:
        target = os.open(parent, DIR)
        try:
            publish_new(source, target, destination.name)
        finally:
            os.close(target)
    finally:
        os.close(source)
    try:
        sync_directory(parent)
    except OSError as error:
        raise OSError('capture was published but its durability is unknown; inspect the destination') from error


def capture(bot, source, target, epoch, operation, key_path, journal_path, owner,
            worktree, database, credentials, destination, *, open_journal=Journal, before_publish=lambda: None,
            after_capture=lambda _result: None, before_capture=lambda: None, capture_scope=nullcontext):
    """The caller must fence PHP, cron, direct database and filesystem writers."""
    key = read_key(key_path)
    wire.identity(bot, source, target, epoch, operation, key)
    destination = Path(destination)
    if not destination.is_absolute() or destination.name in ('', '.', '..'):
        raise ValueError('invalid capture destination')
    parent = private_root(destination.parent, 0)
    root = Path(worktree).resolve(strict=True)
    if root == parent or root in parent.parents:
        raise ValueError('capture destination must be outside the bot worktree')
    if os.path.lexists(destination):
        raise FileExistsError('capture destination already exists')
    stage = parent / ('.capture-recovery-' + bot + '-' + operation + '-' + secrets.token_hex(16))
    try:
        stage.mkdir(mode=0o700)
        directory = stage / 'tree'
        directory.mkdir(mode=0o700)
        with open_journal(journal_path, owner) as journal:
            if journal.pending() is not None:
                raise RuntimeError('a journal import is incomplete')
            before_capture()
            with capture_scope():
                before_publish()
                records = journal.records(bot)
                backup.create(bot, worktree, database, credentials, key_path, directory / 'backup')
                if journal.records(bot) != records:
                    raise RuntimeError('journal changed during offline capture')
                snapshot = wire.encoded(wire.build(bot, source, target, epoch, operation, key, records))
                receipt = pair.make(directory / 'backup', snapshot, bot, source, target, epoch, operation, key)
                write_file(directory / 'journal.json', snapshot)
                write_file(directory / 'pair.json', receipt)
                if journal.records(bot) != records:
                    raise RuntimeError('journal changed during offline capture')
                before_publish()
                sync_directory(directory)
                sync_directory(stage)
                before_publish()
                publish(stage, parent, destination)
                before_publish()
                os.rmdir(stage)
                result = {'botId': bot, 'operationId': operation, 'records': len(records), 'captured': True,
                          'sourceComplete': False, 'safeToActivate': False}
                after_capture(result)
                before_publish()
        return result
    finally:
        if stage.is_dir():
            shutil.rmtree(stage)
