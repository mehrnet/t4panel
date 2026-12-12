#!/usr/bin/env python3
"""Build a private, non-activating package of bot and Telegram recovery data."""
import hmac
import json
import os
from pathlib import Path

from t4panel_recovery_complete_copy import copy_file, copy_set
from t4panel_recovery_complete_verify import receipt, verify
from t4panel_recovery_identity_apply import require_capabilities
from t4panel_recovery_identity_map import read_mapping
from t4panel_recovery_identity_stage import prepare as prepare_mapped, same_mapping, names as mapped_names
from t4panel_recovery_inbox import verify_set
from t4panel_recovery_inbox_tls import read_receipt
from t4panel_recovery_workspace_verify import read_private
from t4panel_telegram_install_paths import DIR, private_root, publish_new
from t4panel_telegram_state_snapshot import MAX_ARCHIVE, _key
from t4panel_telegram_state_tls import TAG, _authenticate, _root
from t4panel_update_snapshot import _sync, _write
from t4panel_webhook_config import unique_fields
from t4panel_write_transfer_format import identity
import t4panel_session_transfer_format as sessions


def names(bot, operation):
    return f'.complete-recovery-{bot}-{operation}', f'complete-recovery-{bot}-{operation}'


def inspect(workspace_dir, bot, source, target, epoch, operation, key, token):
    identity(bot, source, target, epoch, operation, key)
    _key(bot, token, operation, key)
    parent = private_root(Path(workspace_dir), 0)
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
        result.update(verify(final, bot, source, target, epoch, operation, key, token))
        return {**result, 'state': 'published' if entries is None else 'published-with-staging'}
    if entries is None:
        return {**result, 'state': 'absent'}
    if entries == ['tree']:
        tree = private_root(stage / 'tree', 0)
        if os.path.lexists(tree / 'complete.json'):
            result.update(verify(tree, bot, source, target, epoch, operation, key, token))
            return {**result, 'state': 'staged'}
    return {**result, 'state': 'interrupted'}


def same_inputs(prepared, source_root, bot, operation, document, telegram_tag, session):
    saved = read_receipt(prepared / 'source')
    if not hmac.compare_digest(saved, read_receipt(source_root)):
        raise ValueError('recovery package conflicts with the source set')
    same_mapping(prepared / 'workspace' / mapped_names(bot, operation)[1], document)
    data = json.loads(read_private(prepared, 'complete.json', 4096), object_pairs_hook=unique_fields)
    if not hmac.compare_digest(data['telegramTag'], telegram_tag):
        raise ValueError('recovery package conflicts with the Telegram state')
    has_session = os.path.lexists(prepared / 'session.json')
    if has_session != (session is not None) or (has_session and not hmac.compare_digest(
            read_private(prepared, 'session.json', sessions.MAX_BYTES), session)):
        raise ValueError('recovery package conflicts with the session state')


def publish(stage, parent, final, source_root, common, token, document, telegram_tag, session, fault, resumed):
    prepared = stage / 'tree'
    verify(prepared, *common, token)
    same_inputs(prepared, source_root, common[0], common[4], document, telegram_tag, session)
    stage_fd, parent_fd = os.open(stage, DIR), os.open(parent, DIR)
    try:
        before, named = os.fstat(parent_fd), parent.lstat()
        if (before.st_dev, before.st_ino) != (named.st_dev, named.st_ino):
            raise ValueError('recovery package parent changed')
        publish_new(stage_fd, parent_fd, final.name)
        os.fsync(parent_fd)
    finally:
        os.close(stage_fd)
        os.close(parent_fd)
    fault('after_publish')
    os.rmdir(stage)
    _sync(parent)
    return {**verify(final, *common, token), 'path': str(final), 'prepared': True, 'resumed': resumed}


def prepare(source_dir, workspace_dir, bot, source, target, epoch, operation, key, key_path, mapping_path,
            telegram_archive, telegram_tag, token, *, session=None, fault=lambda _stage: None):
    if os.geteuid() != 0 or not isinstance(telegram_tag, str) or not TAG.fullmatch(telegram_tag):
        raise ValueError('invalid recovery package request')
    common = (bot, source, target, epoch, operation, key)
    if session is not None:
        sessions.validate(session, *common)
    source_root = private_root(Path(source_dir), 0)
    parent = private_root(Path(workspace_dir), 0)
    archive = Path(telegram_archive)
    _root(archive.parent, token, 0)
    if (archive.name != f'telegram-state-{bot}-{operation}.tar.gz'
            or parent == source_root or parent in source_root.parents or source_root in parent.parents
            or parent == archive.parent or parent in archive.parent.parents or archive.parent in parent.parents):
        raise ValueError('recovery inputs and package directory must be separate')
    verify_set(source_root, *common)
    derived = _key(bot, token, operation, key)
    _authenticate(archive, bot, derived, telegram_tag, 0)
    document = read_mapping(mapping_path)
    stage_name, final_name = names(bot, operation)
    stage, final = parent / stage_name, parent / final_name
    if os.path.lexists(final):
        if os.path.lexists(stage) and (private_root(stage, 0) and os.listdir(stage)):
            raise RuntimeError('interrupted recovery package requires inspection')
        result = verify(final, *common, token)
        same_inputs(final, source_root, bot, operation, document, telegram_tag, session)
        return {**result, 'path': str(final), 'prepared': True, 'reused': True}
    if os.path.lexists(stage):
        private_root(stage, 0)
        if os.listdir(stage) != ['tree'] or not os.path.lexists(stage / 'tree' / 'complete.json'):
            raise RuntimeError('interrupted recovery package requires inspection')
        return publish(stage, parent, final, source_root, common, token, document, telegram_tag, session, fault, True)
    require_capabilities()
    stage.mkdir(mode=0o700)
    _sync(parent)
    fault('stage_created')
    tree = stage / 'tree'
    tree.mkdir(mode=0o700)
    for name in ('source', 'workspace', 'telegram'):
        (tree / name).mkdir(mode=0o700)
    copy_set(source_root, tree / 'source', bot)
    verify_set(tree / 'source', *common)
    fault('source_copied')
    prepare_mapped(tree / 'source', tree / 'workspace', *common, key_path, mapping_path)
    fault('workspace_prepared')
    copy_file(archive, tree / 'telegram' / archive.name, MAX_ARCHIVE)
    _authenticate(tree / 'telegram' / archive.name, bot, derived, telegram_tag, 0)
    _sync(tree / 'telegram')
    fault('telegram_copied')
    if session is not None:
        _write(tree / 'session.json', session)
    _write(tree / 'complete.json', receipt(tree, *common, telegram_tag))
    _sync(tree)
    _sync(stage)
    fault('ready_sealed')
    return publish(stage, parent, final, source_root, common, token, document, telegram_tag, session, fault, False)
