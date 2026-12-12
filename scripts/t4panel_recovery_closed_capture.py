#!/usr/bin/env python3
"""Capture bot data and recorded-closed Telegram state under cooperating locks."""
import hmac
import os
from pathlib import Path
import secrets
import shutil

from t4panel_backup_transfer_command import read_key
from t4panel_coordinated_recovery import capture_stopped
from t4panel_lifecycle import checked_bot
from t4panel_recovery_capture import publish
from t4panel_recovery_closed_verify import receipt, verify
from t4panel_recovery_inbox import receipt as inbox_receipt
from t4panel_telegram_closed_capture import closed_token
from t4panel_telegram_install_paths import private_root
from t4panel_telegram_state_snapshot import capture as capture_telegram
from t4panel_update_snapshot import _copy, _sync, _write
from t4panel_update_store import UpdateStore
from t4panel_write_transfer_format import identity
from t4panel_session_transfer_state import export_state


def finish(tree, manager, bot, source, target, epoch, operation, key, inbox_root,
           telegram_source, service_uid, service_gid, config_root, session_root, session_seals,
           gate_root, agent_uid):
    source_set = tree / 'source'
    inbox, telegram = source_set / 'inbox', tree / 'telegram'
    inbox.mkdir(mode=0o700)
    telegram.mkdir(mode=0o700)
    store = UpdateStore(bot, inbox_root, owner=manager.root_uid)
    try:
        _copy(store, inbox)
    finally:
        store.close()
    _write(source_set / 'set.json', inbox_receipt(source_set, bot, source, target, epoch, operation, key))
    _sync(source_set)
    token, tag = closed_token(manager, bot, operation, epoch, config_root=config_root)
    result = capture_telegram(bot, token, operation, key, telegram_source, telegram,
                              service_uid=service_uid, service_gid=service_gid)
    again, again_tag = closed_token(manager, bot, operation, epoch, config_root=config_root)
    if not hmac.compare_digest(token, again) or not hmac.compare_digest(tag, again_tag):
        raise RuntimeError('recorded Telegram closure changed during capture')
    if session_root is not None:
        session = export_state(session_root, session_seals, gate_root, agent_uid,
                               bot, source, target, epoch, operation, key)
        _write(tree / 'session.json', session)
    _write(tree / 'closed.json', receipt(tree, bot, source, target, epoch, operation, key, result['tag']))
    verify(tree, bot, source, target, epoch, operation, key, token)
    _sync(telegram)
    _sync(tree)


def capture(manager, bot, source, target, epoch, operation, key_path, journal, owner,
            worktree, database, credentials, destination, *, unit, expected_agent, fences,
            gate_root, inbox_root, epoch_root, telegram_source, service_uid, service_gid, config_root,
            session_root=None, session_seals=None, account_fence=None):
    """Keep local locks; external database writers and Telegram callers remain unverified."""
    checked_bot(bot)
    key = read_key(key_path)
    identity(bot, source, target, epoch, operation, key)
    if (os.geteuid() != 0 or manager.root_uid != 0 or type(service_uid) is not int or service_uid <= 0
            or type(service_gid) is not int or service_gid <= 0):
        raise ValueError('invalid coordinated Telegram capture identity')
    if (session_root is None) != (session_seals is None):
        raise ValueError('session state and enrollment seals must be provided together')
    destination, telegram_source = Path(destination), Path(telegram_source)
    if not destination.is_absolute() or destination.name in ('', '.', '..'):
        raise ValueError('invalid closed recovery destination')
    parent = private_root(destination.parent, 0)
    if (not telegram_source.is_absolute() or os.path.realpath(telegram_source) != str(telegram_source)
            or parent == telegram_source or parent in telegram_source.parents or telegram_source in parent.parents
            or os.path.lexists(destination)):
        raise ValueError('unsafe or existing closed recovery destination')
    stage = parent / ('.recovery-closed-' + bot + '-' + operation + '-' + secrets.token_hex(16))
    try:
        stage.mkdir(mode=0o700)
        tree = stage / 'tree'
        tree.mkdir(mode=0o700)
        (tree / 'source').mkdir(mode=0o700)
        def finish_capture(_result):
            finish(tree, manager, bot, source, target, epoch, operation, key, inbox_root,
                   telegram_source, service_uid, service_gid, config_root, session_root, session_seals,
                   gate_root, owner)
            _sync(stage)
            publish(stage, parent, destination)
        result = capture_stopped(manager, bot, source, target, epoch, operation, key_path, journal, owner,
                                 worktree, database, credentials, tree / 'source' / 'recovery', unit=unit,
                                 expected_agent=expected_agent, fences=fences, gate_root=gate_root,
                                 inbox_root=inbox_root, epoch_root=epoch_root, after_capture=finish_capture,
                                 session_root=session_root, account_fence=account_fence)
        return {**result, 'inboxIncluded': True, 'telegramStateIncluded': True,
                'sessionStateIncluded': session_root is not None,
                'sourceComplete': False, 'safeToActivate': False}
    finally:
        if stage.is_dir():
            shutil.rmtree(stage)
