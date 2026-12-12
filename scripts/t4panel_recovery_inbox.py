#!/usr/bin/env python3
"""Capture a protected bot recovery pair and its durable update inbox together."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil

from t4panel_backup_transfer_command import read_key
from t4panel_coordinated_recovery import capture_stopped
from t4panel_lifecycle import checked_bot
from t4panel_recovery_capture import publish, read_input, verify_capture
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_update_restore import inspect as inspect_inbox
from t4panel_update_snapshot import _copy, _sync, _write
from t4panel_update_snapshot_auth import signature as inbox_signature
from t4panel_update_store import UpdateStore
from t4panel_webhook_config import unique_fields
from t4panel_write_transfer_format import TAG, encoded, identity

DOMAIN = b't4panel-recovery-inbox-v1\x00'
FIELDS = {'schema', 'botId', 'source', 'target', 'epoch', 'operationId', 'pairSha256', 'inboxTag', 'tag'}


def receipt(root, bot, source, target, epoch, operation, key):
    identity(bot, source, target, epoch, operation, key)
    _snapshot, pair = verify_capture(root / 'recovery', bot, source, target, epoch, operation, key)
    inbox_tag = inbox_signature(bot, root / 'inbox', operation, key)
    body = {'schema': 1, 'botId': bot, 'source': source, 'target': target, 'epoch': epoch,
            'operationId': operation, 'pairSha256': hashlib.sha256(pair).hexdigest(), 'inboxTag': inbox_tag}
    body['tag'] = hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()
    return encoded(body)


def validate_receipt(data, bot, source, target, epoch, operation, key):
    identity(bot, source, target, epoch, operation, key)
    if not isinstance(data, bytes) or not 0 < len(data) <= 4096:
        raise ValueError('invalid recovery set receipt')
    value = json.loads(data, object_pairs_hook=unique_fields)
    if (not isinstance(value, dict) or set(value) != FIELDS or type(value['schema']) is not int
            or value['schema'] != 1 or value['botId'] != bot or value['source'] != source
            or value['target'] != target or type(value['epoch']) is not int or value['epoch'] != epoch
            or value['operationId'] != operation or any(not isinstance(value[field], str)
                or not TAG.fullmatch(value[field]) for field in ('pairSha256', 'inboxTag', 'tag'))
            or encoded(value) != data):
        raise ValueError('invalid recovery set receipt')
    body = {name: item for name, item in value.items() if name != 'tag'}
    expected = hmac.new(key, DOMAIN + encoded(body), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, value['tag']):
        raise ValueError('recovery set receipt authentication failed')
    return value


def verify_set(path, bot, source, target, epoch, operation, key):
    checked_bot(bot)
    root = private_root(Path(path), 0)
    directory = os.open(root, DIR)
    try:
        if sorted(os.listdir(directory)) != ['inbox', 'recovery', 'set.json']:
            raise ValueError('incomplete recovery and inbox set')
        inbox = os.open('inbox', DIR, dir_fd=directory)
        try:
            expected_names = ['manifest.json', f'updates-{bot}.seal', f'updates-{bot}.sqlite3']
            if sorted(os.listdir(inbox)) != sorted(expected_names):
                raise ValueError('unexpected inbox snapshot content')
        finally:
            os.close(inbox)
        saved = read_input(directory, 'set.json', 4096)
        validate_receipt(saved, bot, source, target, epoch, operation, key)
        expected = receipt(root, bot, source, target, epoch, operation, key)
        if not hmac.compare_digest(saved, expected):
            raise ValueError('recovery and inbox set authentication failed')
        manifest, _token = inspect_inbox(bot, root / 'inbox')
        return {'botId': bot, 'operationId': operation, 'verified': True, 'inboxTotal': manifest['total'],
                'telegramStateIncluded': False, 'safeToActivate': False}
    finally:
        os.close(directory)


def capture_with_inbox(manager, bot, source, target, epoch, operation, key_path, journal, owner,
                       worktree, database, credentials, destination, *, unit, expected_agent,
                       fences, gate_root, inbox_root, epoch_root, account_fence=None):
    """Publish one set while cooperating runtime, dispatcher and intake locks are held."""
    checked_bot(bot)
    key = read_key(key_path)
    identity(bot, source, target, epoch, operation, key)
    destination = Path(destination)
    if not destination.is_absolute() or destination.name in ('', '.', '..'):
        raise ValueError('invalid recovery set destination')
    parent = private_root(destination.parent, 0)
    root = Path(worktree).resolve(strict=True)
    if root == parent or root in parent.parents or os.path.lexists(destination):
        raise ValueError('unsafe or existing recovery set destination')
    stage = parent / ('.recovery-inbox-' + bot + '-' + operation + '-' + secrets.token_hex(16))
    try:
        stage.mkdir(mode=0o700)
        tree = stage / 'tree'
        tree.mkdir(mode=0o700)
        def finish(_result):
            inbox = tree / 'inbox'
            inbox.mkdir(mode=0o700)
            store = UpdateStore(bot, inbox_root, owner=manager.root_uid)
            try:
                _copy(store, inbox)
            finally:
                store.close()
            _write(tree / 'set.json', receipt(tree, bot, source, target, epoch, operation, key))
            _sync(tree)
            _sync(stage)
            publish(stage, parent, destination)
        result = capture_stopped(manager, bot, source, target, epoch, operation, key_path, journal, owner,
                                 worktree, database, credentials, tree / 'recovery', unit=unit,
                                 expected_agent=expected_agent, fences=fences, gate_root=gate_root,
                                 inbox_root=inbox_root, epoch_root=epoch_root, after_capture=finish,
                                 account_fence=account_fence)
        result.update({'inboxIncluded': True, 'telegramStateIncluded': False})
        return result
    finally:
        if stage.is_dir():
            shutil.rmtree(stage)
