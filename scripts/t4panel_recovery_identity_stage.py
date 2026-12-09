#!/usr/bin/env python3
"""Prepare a separately mapped recovery tree without activating a bot."""
import hmac
import os
from pathlib import Path

import t4panel_backup_bundle as backup
import t4panel_backup_manifest as spec
import t4panel_recovery_identity_apply as applied
import t4panel_recovery_identity_map as identity
import t4panel_write_transfer_format as wire
from t4panel_recovery_identity_verify import receipt, verify
from t4panel_recovery_workspace_verify import read_private, source_data
from t4panel_telegram_install_paths import DIR, private_root, publish_new
from t4panel_update_restore import _copy as copy_inbox
from t4panel_update_snapshot import _sync, _write


def names(bot, operation):
    return f'.mapping-recovery-{bot}-{operation}', f'mapped-recovery-{bot}-{operation}'


def same_mapping(root, document):
    if not hmac.compare_digest(read_private(root, 'mapping.json', 128 * 1024), wire.encoded(document)):
        raise ValueError('mapped recovery identity document conflicts with the existing workspace')


def inspect(source_dir, workspace_dir, bot, source, target, epoch, operation, key):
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
        result.update(verify(final, source_root, bot, source, target, epoch, operation, key))
        return {**result, 'state': 'published' if entries is None else 'published-with-staging'}
    if entries is None:
        return {**result, 'state': 'absent'}
    if entries == ['tree']:
        tree = private_root(stage / 'tree', 0)
        if os.path.lexists(tree / 'ready.json'):
            result.update(verify(tree, source_root, bot, source, target, epoch, operation, key))
            return {**result, 'state': 'staged'}
    return {**result, 'state': 'interrupted'}


def publish(stage, parent, final, source_root, bot, source, target, epoch, operation, key, document, fault, resumed):
    prepared = stage / 'tree'
    verify(prepared, source_root, bot, source, target, epoch, operation, key)
    same_mapping(prepared, document)
    stage_fd, parent_fd = os.open(stage, DIR), os.open(parent, DIR)
    try:
        before, named = os.fstat(parent_fd), parent.lstat()
        if (before.st_dev, before.st_ino) != (named.st_dev, named.st_ino):
            raise ValueError('recovery parent changed during mapping')
        publish_new(stage_fd, parent_fd, final.name)
        os.fsync(parent_fd)
    finally:
        os.close(stage_fd)
        os.close(parent_fd)
    fault('after_publish')
    os.rmdir(stage)
    _sync(parent)
    result = verify(final, source_root, bot, source, target, epoch, operation, key)
    return {**result, 'path': str(final), 'prepared': True, 'reused': False, 'resumed': resumed}


def prepare(source_dir, workspace_dir, bot, source, target, epoch, operation, key, key_path, mapping_path,
            *, fault=lambda _stage: None):
    source_root = private_root(Path(source_dir), 0)
    parent = private_root(Path(workspace_dir), 0)
    if parent == source_root or parent in source_root.parents or source_root in parent.parents:
        raise ValueError('recovery set and mapping workspace must have separate private roots')
    saved, snapshot, manifest, inbox, token = source_data(source_root, bot, source, target, epoch, operation, key)
    document = identity.read_mapping(mapping_path)
    identity.plan(manifest, document)
    stage_name, final_name = names(bot, operation)
    stage, final = parent / stage_name, parent / final_name
    if os.path.lexists(final):
        if os.path.lexists(stage):
            private_root(stage, 0)
            if os.listdir(stage):
                raise RuntimeError('interrupted identity mapping requires inspection')
        result = verify(final, source_root, bot, source, target, epoch, operation, key)
        same_mapping(final, document)
        return {**result, 'path': str(final), 'prepared': True, 'reused': True}
    if os.path.lexists(stage):
        private_root(stage, 0)
        if os.listdir(stage) != ['tree'] or not os.path.lexists(stage / 'tree' / 'ready.json'):
            raise RuntimeError('interrupted identity mapping requires inspection')
        return publish(stage, parent, final, source_root, bot, source, target, epoch, operation, key, document, fault, True)
    applied.require_capabilities()
    stage.mkdir(mode=0o700)
    _sync(parent)
    fault('stage_created')
    actual = backup.restore_bundle(bot, source_root / 'recovery' / 'backup', key_path, stage / 'tree')
    if actual != manifest:
        raise ValueError('mapped recovery manifest differs from the source')
    fault('backup_restored')
    applied.apply(stage, bot, operation, manifest, document)
    fault('metadata_applied')
    _write(stage / 'tree' / 'journal.json', snapshot)
    destination = stage / 'tree' / 'inbox'
    destination.mkdir(mode=0o700)
    copy_inbox(bot, source_root / 'inbox', destination, inbox, token, 0)
    _write(destination / 'manifest.json', read_private(source_root / 'inbox', 'manifest.json', 4096))
    _sync(destination)
    fault('inbox_restored')
    _write(stage / 'tree' / 'manifest.json', spec.encode(manifest))
    _write(stage / 'tree' / 'mapping.json', wire.encoded(document))
    _write(stage / 'tree' / 'ready.json', receipt(bot, source, target, epoch, operation, key, saved, manifest, document))
    _sync(stage / 'tree')
    _sync(stage)
    fault('ready_sealed')
    return publish(stage, parent, final, source_root, bot, source, target, epoch, operation, key, document, fault, False)
