#!/usr/bin/env python3
"""Verify every component of a private, prepared recovery workspace."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import tarfile

import t4panel_backup_build as build
import t4panel_backup_manifest as spec
import t4panel_backup_restore as restore
import t4panel_recovery_inbox as recovery
import t4panel_write_transfer_format as wire
from t4panel_recovery_capture import read_input, verify_capture
from t4panel_recovery_inbox_tls import read_receipt
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_update_restore import inspect as inspect_inbox
from t4panel_webhook_config import unique_fields

DOMAIN = b't4panel-prepared-recovery-v1\x00'
FIELDS = {'schema', 'botId', 'source', 'target', 'epoch', 'operationId', 'setSha256', 'manifestSha256', 'tag'}


def read_private(root, name, limit):
    descriptor = os.open(root, DIR)
    try:
        return read_input(descriptor, name, limit)
    finally:
        os.close(descriptor)


def source_data(root, bot, source, target, epoch, operation, key):
    root = private_root(Path(root), 0)
    recovery.verify_set(root, bot, source, target, epoch, operation, key)
    receipt = read_receipt(root)
    snapshot, _pair = verify_capture(root / 'recovery', bot, source, target, epoch, operation, key)
    archive_path = root / 'recovery' / 'backup' / 'backup.tar.gz'
    with tarfile.open(archive_path, mode='r:gz') as archive:
        manifest = restore.manifest_from(archive)
    inbox, token = inspect_inbox(bot, root / 'inbox')
    return receipt, snapshot, manifest, inbox, token


def make_receipt(bot, source, target, epoch, operation, key, saved, manifest):
    body = {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
            'operationId': operation, 'setSha256': hashlib.sha256(saved).hexdigest(),
            'manifestSha256': hashlib.sha256(spec.encode(manifest)).hexdigest()}
    body['tag'] = hmac.new(key, DOMAIN + wire.encoded(body), hashlib.sha256).hexdigest()
    return wire.encoded(body)


def check_tree(root, manifest):
    restored = private_root(root / 'restored', 0)
    if sorted(os.listdir(restored)) != ['database.sql', 'tree']:
        raise ValueError('unexpected prepared backup contents')
    if spec.digest(restored / 'database.sql') != manifest['sqlSha256']:
        raise ValueError('prepared SQL differs from the authenticated backup')
    actual = build.tree_entries(restored / 'tree')
    expected = manifest['files']
    for item, original in zip(actual, expected):
        if 'mtimeNs' not in original:
            item.pop('mtimeNs', None)
    if actual != expected:
        raise ValueError('prepared worktree differs from the authenticated backup')


def verify_workspace(path, source_root, bot, source, target, epoch, operation, key):
    root = private_root(Path(path), 0)
    if sorted(os.listdir(root)) != ['inbox', 'journal.json', 'manifest.json', 'ready.json', 'restored']:
        raise ValueError('incomplete prepared recovery workspace')
    saved, snapshot, manifest, inbox, token = source_data(source_root, bot, source, target, epoch, operation, key)
    ready = read_private(root, 'ready.json', 4096)
    parsed = json.loads(ready, object_pairs_hook=unique_fields)
    if (not isinstance(parsed, dict) or set(parsed) != FIELDS
            or not hmac.compare_digest(ready, make_receipt(bot, source, target, epoch, operation, key, saved, manifest))):
        raise ValueError('prepared recovery receipt does not match the source set')
    if read_private(root, 'manifest.json', spec.MAX_MANIFEST) != spec.encode(manifest):
        raise ValueError('prepared manifest differs from the authenticated backup')
    if not hmac.compare_digest(read_private(root, 'journal.json', wire.MAX_BYTES), snapshot):
        raise ValueError('prepared journal differs from the source set')
    expected_inbox = ['manifest.json', f'updates-{bot}.seal', f'updates-{bot}.sqlite3']
    inbox_root = private_root(root / 'inbox', 0)
    if sorted(os.listdir(inbox_root)) != sorted(expected_inbox) or inspect_inbox(bot, inbox_root) != (inbox, token):
        raise ValueError('prepared inbox differs from the source set')
    check_tree(root, manifest)
    recovery.verify_set(source_root, bot, source, target, epoch, operation, key)
    if not hmac.compare_digest(saved, read_receipt(source_root)):
        raise ValueError('source recovery set changed during verification')
    return {'botId': bot, 'operationId': operation, 'verified': True, 'inboxTotal': inbox['total'],
            'filesystemMetadataRecorded': manifest['schema'] == 2, 'metadataApplied': False,
            'sqlImported': False, 'telegramStateIncluded': False, 'sourceComplete': False, 'safeToActivate': False}
