#!/usr/bin/env python3
"""Prepare one complete recovery set without changing any live bot."""
import os
from pathlib import Path

import t4panel_backup_bundle as backup
import t4panel_backup_manifest as spec
from t4panel_lifecycle import checked_bot
from t4panel_recovery_workspace_verify import make_receipt, read_private, source_data, verify_workspace
from t4panel_telegram_install_paths import DIR, private_root, publish_new
from t4panel_update_restore import _copy as copy_inbox
from t4panel_update_snapshot import _sync, _write


def names(bot, operation):
    return f'.preparing-recovery-{bot}-{operation}', f'prepared-recovery-{bot}-{operation}'


def inspect_workspace(source_dir, workspace_dir, bot, source, target, epoch, operation, key):
    checked_bot(bot)
    source_root = private_root(Path(source_dir), 0)
    parent = private_root(Path(workspace_dir), 0)
    source_data(source_root, bot, source, target, epoch, operation, key)
    stage_name, final_name = names(bot, operation)
    stage, final = parent / stage_name, parent / final_name
    result = {'botId': bot, 'operationId': operation, 'verified': False, 'safeToActivate': False}
    entries = None
    if os.path.lexists(stage):
        private_root(stage, 0)
        entries = os.listdir(stage)
        if entries not in ([], ['tree']):
            return {**result, 'state': 'unrecognized-staging'}
    if os.path.lexists(final):
        if entries not in (None, []):
            return {**result, 'state': 'conflicting-staging'}
        result.update(verify_workspace(final, source_root, bot, source, target, epoch, operation, key))
        return {**result, 'state': 'published' if entries is None else 'published-with-staging'}
    if entries is None:
        return {**result, 'state': 'absent'}
    if entries == ['tree']:
        tree = private_root(stage / 'tree', 0)
        if os.path.lexists(tree / 'ready.json'):
            result.update(verify_workspace(tree, source_root, bot, source, target, epoch, operation, key))
            return {**result, 'state': 'staged'}
    return {**result, 'state': 'interrupted'}


def make_tree(stage, source_root, bot, source, target, epoch, operation, key, key_path, fault):
    receipt, snapshot, manifest, inbox, token = source_data(source_root, bot, source, target, epoch, operation, key)
    tree = stage / 'tree'
    tree.mkdir(mode=0o700)
    actual = backup.restore_bundle(bot, source_root / 'recovery' / 'backup', key_path, tree / 'restored')
    if actual != manifest:
        raise ValueError('recovered manifest differs from the authenticated source')
    fault('backup_restored')
    _write(tree / 'journal.json', snapshot)
    _write(tree / 'manifest.json', spec.encode(manifest))
    fault('journal_copied')
    destination = tree / 'inbox'
    destination.mkdir(mode=0o700)
    copy_inbox(bot, source_root / 'inbox', destination, inbox, token, 0)
    manifest_data = read_private(source_root / 'inbox', 'manifest.json', 4096)
    _write(destination / 'manifest.json', manifest_data)
    _sync(destination)
    fault('inbox_restored')
    _write(tree / 'ready.json', make_receipt(bot, source, target, epoch, operation, key, receipt, manifest))
    _sync(tree)
    _sync(stage)
    verify_workspace(tree, source_root, bot, source, target, epoch, operation, key)
    fault('ready_sealed')
    return tree


def publish_ready(stage, parent, final, source_root, bot, source, target, epoch, operation, key, fault, *, resumed):
    verify_workspace(stage / 'tree', source_root, bot, source, target, epoch, operation, key)
    stage_fd, parent_fd = os.open(stage, DIR), os.open(parent, DIR)
    try:
        before, named = os.fstat(parent_fd), parent.lstat()
        if (before.st_dev, before.st_ino) != (named.st_dev, named.st_ino):
            raise ValueError('workspace parent changed during preparation')
        publish_new(stage_fd, parent_fd, final.name)
        os.fsync(parent_fd)
    finally:
        os.close(stage_fd)
        os.close(parent_fd)
    fault('after_publish')
    os.rmdir(stage)
    _sync(parent)
    result = verify_workspace(final, source_root, bot, source, target, epoch, operation, key)
    return {**result, 'path': str(final), 'prepared': True, 'reused': False, 'resumed': resumed}


def prepare_workspace(source_dir, workspace_dir, bot, source, target, epoch, operation, key, key_path,
                      *, fault=lambda _stage: None):
    checked_bot(bot)
    source_root = private_root(Path(source_dir), 0)
    parent = private_root(Path(workspace_dir), 0)
    if parent == source_root or parent in source_root.parents or source_root in parent.parents:
        raise ValueError('recovery set and workspace must have separate private roots')
    source_data(source_root, bot, source, target, epoch, operation, key)
    stage_name, final_name = names(bot, operation)
    stage, final = parent / stage_name, parent / final_name
    if os.path.lexists(final):
        if os.path.lexists(stage) and (not stage.is_dir() or stage.is_symlink() or os.listdir(stage)):
            raise RuntimeError('interrupted preparation requires inspection')
        result = verify_workspace(final, source_root, bot, source, target, epoch, operation, key)
        return {**result, 'path': str(final), 'prepared': True, 'reused': True}
    if os.path.lexists(stage):
        private_root(stage, 0)
        if os.listdir(stage) != ['tree'] or not os.path.lexists(stage / 'tree' / 'ready.json'):
            raise RuntimeError('interrupted preparation requires inspection')
        return publish_ready(stage, parent, final, source_root, bot, source, target, epoch, operation,
                             key, fault, resumed=True)
    stage.mkdir(mode=0o700)
    _sync(parent)
    fault('stage_created')
    make_tree(stage, source_root, bot, source, target, epoch, operation, key, key_path, fault)
    return publish_ready(stage, parent, final, source_root, bot, source, target, epoch, operation,
                         key, fault, resumed=False)
