#!/usr/bin/env python3
"""Monotonically merge a test-bot backup's session state behind an access gate."""
import hmac
import hashlib
import os
from pathlib import Path

from t4panel_backup_auth import checked_key
from t4panel_backup_transfer_auth import ZONE
from t4panel_held_flock import verify as held_lock
from t4panel_recovery_capture import read_input
from t4panel_scheduler_control import control_lock
from t4panel_session_transfer_agent import SessionAgent
from t4panel_telegram_install_paths import DIR, private_root
import t4panel_sealed_backup_auth as auth
import t4panel_session_backup_format as wire
import t4panel_session_transfer_state as state
import t4panel_stopped_backup_set as stopped


def snapshot(parent, root, bot, source, operation, key):
    info = private_root(root, 0).stat()
    opened = os.fstat(parent)
    if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
        raise ValueError('backup directory changed')
    if sorted(os.listdir(parent)) != ['backup', 'inbox', 'journal.json', 'session.json', 'set.json']:
        raise ValueError('session backup is incomplete')
    header = auth.header(root, bot, operation, key)
    if header['schema'] not in stopped.SESSION_SCHEMAS or header['journalZone'] != source:
        raise ValueError('session backup identity does not match')
    raw = read_input(parent, 'session.json', wire.MAX_BYTES)
    digest = header['sessionSha256']
    if not isinstance(digest, str) or not stopped.TAG.fullmatch(digest) \
            or not hmac.compare_digest(digest, hashlib.sha256(raw).hexdigest()):
        raise ValueError('session backup digest changed')
    value = wire.verify(raw, bot, source, operation, stopped.session_key(key))
    named = root.lstat()
    if (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino):
        raise ValueError('backup directory changed')
    return raw, value


def merge(bot, source, target, operation, key, backup, *, unit, expected_agent, owner, group,
          session_root, session_seals, gate_root, control_root, before_publish=lambda: None,
          after_publish=lambda: None):
    """Keep the target gate closed; this does not prove source freshness or ownership."""
    key = checked_key(key)
    wire.identity(bot, source, operation, stopped.session_key(key))
    if (os.geteuid() != 0 or type(owner) is not int or owner <= 0 or type(group) is not int or group <= 0
            or not isinstance(target, str) or not ZONE.fullmatch(target)):
        raise ValueError('invalid session backup merge identity')
    root = private_root(Path(backup), 0)
    parent = os.open(root, DIR)
    try:
        raw, value = snapshot(parent, root, bot, source, operation, key)
        with control_lock(bot, root=control_root):
            agent = SessionAgent(unit, expected_agent, owner, session_root, gate_root, target)
            with state.locked(session_root, session_seals, gate_root, bot, owner) as directory:
                if os.fstat(directory).st_gid != group:
                    raise ValueError('session backup target group changed')
                lock = state.open_file(directory, bot + '.lock', owner, 0o600, 0,
                                       group=os.fstat(directory).st_gid)
                try:
                    before = state.state(directory, bot, owner)
                    after = (max(before[0], value['cutoff']), max(before[1], value['latestIssued']))
                    def verify(expected):
                        agent.verify()
                        state.verify_gate(gate_root, bot)
                        state.verify_seal(session_seals, bot)
                        current = state.directory(session_root, owner, 0o700)
                        try:
                            if (os.fstat(current).st_dev, os.fstat(current).st_ino) != (
                                    os.fstat(directory).st_dev, os.fstat(directory).st_ino):
                                raise ValueError('session directory changed during backup merge')
                            named_fd = state.open_file(current, bot + '.lock', owner, 0o600, 0,
                                                       group=os.fstat(directory).st_gid)
                            try:
                                named, held = os.fstat(named_fd), os.fstat(lock)
                                if (named.st_dev, named.st_ino) != (held.st_dev, held.st_ino):
                                    raise ValueError('session lock changed during backup merge')
                            finally:
                                os.close(named_fd)
                        finally:
                            os.close(current)
                        held_lock(lock)
                        if state.state(directory, bot, owner) != expected:
                            raise RuntimeError('session state changed during backup merge')
                        if not hmac.compare_digest(snapshot(parent, root, bot, source, operation, key)[0], raw):
                            raise ValueError('session backup changed during merge')
                    verify(before)
                    before_publish()
                    verify(before)
                    if after != before:
                        state.publish(directory, bot, owner, group, *after)
                    else:
                        state.sync_state(directory, bot, owner)
                    verify(after)
                    after_publish()
                    verify(after)
                finally:
                    os.close(lock)
        return {'botId': bot, 'sessionStateApplied': True, 'changed': after != before,
                'backupFullyVerified': False, 'safeToActivate': False}
    finally:
        os.close(parent)
