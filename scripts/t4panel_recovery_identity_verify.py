#!/usr/bin/env python3
"""Verify a mapped worktree against its authenticated recovery set."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import stat

import t4panel_backup_manifest as spec
import t4panel_recovery_identity_apply as applied
import t4panel_recovery_identity_map as identity
import t4panel_write_transfer_format as wire
from t4panel_recovery_workspace_verify import read_private, source_data
from t4panel_telegram_install_paths import private_root
from t4panel_update_restore import inspect as inspect_inbox
from t4panel_webhook_config import unique_fields

DOMAIN = b't4panel-mapped-recovery-v1\x00'


def receipt(bot, source, target, epoch, operation, key, saved, manifest, mapping):
    body = {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
            'operationId': operation, 'setSha256': hashlib.sha256(saved).hexdigest(),
            'manifestSha256': hashlib.sha256(spec.encode(manifest)).hexdigest(),
            'mappingSha256': hashlib.sha256(wire.encoded(mapping)).hexdigest()}
    body['tag'] = hmac.new(key, DOMAIN + wire.encoded(body), hashlib.sha256).hexdigest()
    return wire.encoded(body)


def verify(path, source_root, bot, source, target, epoch, operation, key):
    root = private_root(Path(path), 0)
    if sorted(os.listdir(root)) != ['database.sql', 'inbox', 'journal.json', 'manifest.json', 'mapping.json', 'ready.json', 'tree']:
        raise ValueError('incomplete mapped recovery workspace')
    saved, snapshot, manifest, inbox, token = source_data(source_root, bot, source, target, epoch, operation, key)
    raw = read_private(root, 'mapping.json', 128 * 1024)
    document = json.loads(raw, object_pairs_hook=unique_fields)
    if raw != wire.encoded(document):
        raise ValueError('invalid mapped recovery identity document')
    expected = identity.plan(manifest, document)
    if not hmac.compare_digest(read_private(root, 'ready.json', 4096),
                               receipt(bot, source, target, epoch, operation, key, saved, manifest, document)):
        raise ValueError('mapped recovery receipt does not match the source set')
    if read_private(root, 'manifest.json', spec.MAX_MANIFEST) != spec.encode(manifest):
        raise ValueError('mapped recovery manifest does not match the source set')
    sql = root / 'database.sql'
    info = sql.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600 or spec.digest(sql) != manifest['sqlSha256']):
        raise ValueError('mapped recovery SQL differs from the source set')
    if not hmac.compare_digest(read_private(root, 'journal.json', wire.MAX_BYTES), snapshot):
        raise ValueError('mapped recovery journal differs from the source set')
    inbox_root = private_root(root / 'inbox', 0)
    expected_names = ['manifest.json', f'updates-{bot}.seal', f'updates-{bot}.sqlite3']
    if sorted(os.listdir(inbox_root)) != sorted(expected_names) or inspect_inbox(bot, inbox_root) != (inbox, token):
        raise ValueError('mapped recovery inbox differs from the source set')
    applied.verify_tree(root / 'tree', manifest, expected)
    again, *_rest = source_data(source_root, bot, source, target, epoch, operation, key)
    if not hmac.compare_digest(saved, again):
        raise ValueError('source recovery set changed during verification')
    return {'botId': bot, 'operationId': operation, 'verified': True, 'metadataApplied': True,
            'inboxIncluded': True, 'journalIncluded': True, 'sqlImported': False,
            'telegramStateIncluded': False, 'safeToActivate': False}
