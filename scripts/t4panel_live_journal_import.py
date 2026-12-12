#!/usr/bin/env python3
"""Resume a bot-scoped journal import while a compatible shared agent runs."""
import hashlib
import hmac
import os

from t4panel_backup_auth import checked_key
from t4panel_backup_transfer_auth import OPERATION, ZONE
from t4panel_held_flock import verify as held_lock
from t4panel_journal_start_guard import verify as verify_start
from t4panel_live_agent_identity import AgentIdentity
from t4panel_live_journal_backup import open_backup, snapshot
from t4panel_live_journal_import_io import ImportJournal
from t4panel_live_recovery import open_fence, verify_fence_root
from t4panel_mutation_fence_seal import verify as verify_seal
from t4panel_scheduler_control import control_lock
from t4panel_session_transfer_capability import verify as capability
from t4panel_session_transfer_state import verify_gate
from t4panel_write_transfer import plan
from t4panel_write_transfer_format import encoded
import t4panel_live_journal_format as wire
import t4panel_stopped_backup_set as stopped

DOMAIN = b't4panel-live-bot-journal-import-v1\0'


def marker(bot, source, target, backup_operation, operation, key, raw):
    body = {'schema': 1, 'botId': bot, 'source': source, 'target': target,
            'backupOperation': backup_operation, 'operationId': operation,
            'snapshotSha256': hashlib.sha256(raw).hexdigest()}
    tag = hmac.new(stopped.journal_key(key), DOMAIN + encoded(body), hashlib.sha256).hexdigest()
    return encoded({**body, 'tag': tag})


def import_locked(journal, bot, operation, records, expected, verify, fault):
    pending = journal.pending_bot(bot, expected)
    journal.clean_marker_stage(bot, operation, expected, pending)
    if pending is None:
        plan(journal.records(bot), records)
        verify(False)
        journal.prepare_bot_marker(bot, operation, expected, fault)
    verify(True)
    journal.clean_record_stages(bot, operation)
    missing = plan(journal.records(bot), records)
    for item in missing:
        verify(True)
        journal.publish_bot(bot, operation, item, fault)
    if plan(journal.records(bot), records):
        raise RuntimeError('bot journal import is incomplete')
    verify(True)
    fault('before_complete')
    verify(True)
    os.unlink(journal.marker_name(bot), dir_fd=journal.directory)
    os.fsync(journal.directory)
    fault('marker_removed')
    verify(False)
    return len(missing)


def import_backup(bot, source, target, backup_operation, operation, key, backup, *, unit, expected_agent,
                  owner, journal_root, fences, gate_root, session_root, control_root, policy_path,
                  attestation_root, fault=lambda _stage: None):
    """The gate remains closed; this does not establish source freshness or ownership."""
    key = checked_key(key)
    wire.identity(bot, source, backup_operation, stopped.journal_key(key))
    if (os.geteuid() != 0 or type(owner) is not int or owner <= 0 or not isinstance(target, str)
            or not ZONE.fullmatch(target) or not isinstance(operation, str) or not OPERATION.fullmatch(operation)):
        raise ValueError('invalid live journal import identity')
    root, parent = open_backup(backup)
    try:
        raw, value = snapshot(parent, root, bot, source, backup_operation, key)
        expected = marker(bot, source, target, backup_operation, operation, key, raw)
        with control_lock(bot, root=control_root):
            verify_gate(gate_root, bot)
            identity = AgentIdentity(unit, expected_agent, journal_root, fences, owner,
                {'T4PANEL_AGENT_ACCESS_GATE_ROOT': gate_root, 'T4PANEL_AGENT_REVOCATION_ROOT': session_root}, target)
            capability(identity.pid, 'journal')
            verify_start(identity.invocation, expected_agent, policy_path, journal_root, owner, attestation_root)
            directory, fence = open_fence(fences, bot)
            try:
                with ImportJournal(journal_root, owner, identity) as journal:
                    def verify(active):
                        verify_fence_root(fences, directory)
                        verify_seal(directory, bot, os.fstat(fence), 0)
                        held_lock(fence)
                        journal.check_root()
                        capability(identity.pid, 'journal')
                        verify_start(identity.invocation, expected_agent, policy_path, journal_root, owner,
                                     attestation_root)
                        verify_gate(gate_root, bot)
                        if journal.pending() is not None:
                            raise RuntimeError('a global journal import is incomplete')
                        if not hmac.compare_digest(snapshot(parent, root, bot, source, backup_operation, key)[0], raw):
                            raise ValueError('journal backup changed during import')
                        current = journal.pending_bot(bot, expected)
                        if (current is not None) != active:
                            raise RuntimeError('bot import marker changed')
                    verify(False if journal.pending_bot(bot, expected) is None else True)
                    imported = import_locked(journal, bot, operation, value['records'], expected, verify, fault)
            finally:
                os.close(fence)
                os.close(directory)
        return {'botId': bot, 'records': len(value['records']), 'imported': imported,
                'backupFullyVerified': False, 'safeToActivate': False}
    finally:
        os.close(parent)
