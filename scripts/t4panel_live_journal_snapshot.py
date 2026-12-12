#!/usr/bin/env python3
"""Capture selected-bot journal evidence without stopping the shared agent."""
import os
from pathlib import Path
import secrets

from t4panel_backup_transfer_command import read_key
from t4panel_live_agent_identity import AgentIdentity
from t4panel_live_recovery import AgentJournal, open_fence, verify_fence_root
from t4panel_mutation_fence_seal import verify as verify_seal
from t4panel_telegram_install_paths import DIR, private_root
import t4panel_live_journal_format as wire


def parent_check(path, fd):
    private_root(path, 0)
    opened, named = os.fstat(fd), path.lstat()
    if (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino):
        raise ValueError('snapshot directory changed')


def write_snapshot(parent, fd, name, data, verify):
    temporary = '.journal-snapshot-' + secrets.token_hex(16)
    created = False
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                             0o600, dir_fd=fd)
        created = True
        with os.fdopen(descriptor, 'wb') as output:
            os.fchmod(output.fileno(), 0o600)
            if output.write(data) != len(data):
                raise OSError('incomplete journal snapshot')
            output.flush(); os.fsync(output.fileno())
        parent_check(parent, fd); verify()
        os.link(temporary, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        os.fsync(fd)
        verify(); parent_check(parent, fd)
        os.unlink(temporary, dir_fd=fd); created = False
        os.fsync(fd)
    finally:
        if created:
            try:
                os.unlink(temporary, dir_fd=fd); os.fsync(fd)
            except FileNotFoundError:
                pass


def capture(bot, zone, snapshot, key_path, journal_path, owner, destination, *, unit, expected_agent,
            fences, session_root, registry=None, before_publish=lambda: None):
    """The result is evidence only; it is not a full backup or activation proof."""
    key = read_key(key_path)
    wire.identity(bot, zone, snapshot, key)
    parent = private_root(Path(destination), 0)
    name = f'journal-{bot}-{snapshot}.json'
    identity = AgentIdentity(unit, expected_agent, journal_path, fences, owner,
        {'T4PANEL_AGENT_REVOCATION_ROOT': session_root}, zone, registry)
    directory, lock = open_fence(fences, bot)
    try:
        def verify():
            verify_fence_root(fences, directory)
            verify_seal(directory, bot, os.fstat(lock), 0)
        with AgentJournal(journal_path, owner, identity) as journal:
            verify(); journal.check_root()
            if journal.pending() is not None:
                raise RuntimeError('a journal import is incomplete')
            records = journal.records(bot)
            data = wire.build(bot, zone, snapshot, key, records)
            parent_fd = os.open(parent, DIR)
            try:
                def verify_capture():
                    verify(); journal.check_root()
                    if journal.pending() is not None:
                        raise RuntimeError('a journal import is incomplete')
                    if journal.records(bot) != records:
                        raise RuntimeError('selected journal changed during snapshot')
                before_publish()
                write_snapshot(parent, parent_fd, name, data, verify_capture)
                verify_capture()
            finally:
                os.close(parent_fd)
        return {'botId': bot, 'snapshotId': snapshot, 'records': len(records), 'captured': True,
                'sourceComplete': False, 'safeToActivate': False}
    finally:
        os.close(lock); os.close(directory)
