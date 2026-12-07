#!/usr/bin/env python3
"""Compare authenticated source evidence with a fenced target without mutations."""
import hashlib
import hmac
from itertools import chain, islice
import os

from t4panel_legacy_inbox_apply import _verify_fallbacks
from t4panel_legacy_inbox_capture import sign_captured
from t4panel_legacy_inbox_scan import _directory, _read, read_pending, scan, MAX_DONE, MAX_PENDING, MAX_PAYLOAD
from t4panel_legacy_journal_evidence import MAX_RECORDS, verify
from t4panel_legacy_journal_target import imported, opaque, state
from t4panel_migration_attestation import _read_fence
from t4panel_scheduler_control import control_lock
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import lock as intake_lock, paused


def _raw_pending(root, update_id, owner):
    root = private_root(root, owner)
    parent = os.open(root, DIR)
    try:
        info = os.fstat(parent)
        directory = _directory(parent, 'pending', owner, info.st_dev)
        try:
            return _read(directory, f'{update_id}.json', owner, info.st_dev, MAX_PAYLOAD)
        finally:
            os.close(directory)
    finally:
        os.close(parent)


def _numeric(key):
    if not key.isascii() or not key.isdigit():
        return None
    value = int(key)
    return value if str(value) == key and value <= 9223372036854775807 else None


def _catalog(snapshot, evidence):
    pending = {str(item[0]) for item in snapshot['pending']}
    done = {str(item[0]) for item in snapshot['done']}
    fallback = {item[0] for item in snapshot['fallbackDone']}
    known = set()
    for item in evidence['records']:
        key = item['key']
        if key not in pending and key not in done and key not in fallback:
            raise ValueError('source evidence has no corresponding captured update')
        if item['status'] in ('accepted', 'executing') and key not in pending:
            raise ValueError('source evidence has no corresponding pending update')
        known.add(key)
    extras = sorted((pending | done | fallback) - known)
    return pending, done, fallback, extras


def _entry(store, operation, snapshot_root, owner, record, pending, done, fallback):
    key, source = record['key'], record['status']
    number = _numeric(key)
    if key in pending:
        if number is None:
            raise ValueError('captured pending update key is invalid')
        raw = _raw_pending(snapshot_root, number, owner)
        if source != 'legacy_unknown' and not hmac.compare_digest(hashlib.sha256(raw.strip()).hexdigest(), record['payloadSha256']):
            raise ValueError('source evidence conflicts with captured pending content')
        payload, _, _ = read_pending(snapshot_root, number, owner)
        target = state(store, number, payload)
    elif key in done or key in fallback:
        if source not in ('completed', 'legacy_unknown'):
            raise ValueError('source evidence has no corresponding pending update')
        target = opaque(store, operation, key) if number is None else state(store, number, None)
    else:
        raise ValueError('source evidence has no corresponding captured update')
    return {'sequence': record.get('sequence'), 'key': key, 'sourceState': source, 'targetState': target}


def _report(store, operation, snapshot_root, owner, snapshot, evidence, offset, limit):
    pending, done, fallback, extras = _catalog(snapshot, evidence)
    _verify_fallbacks(store.db, operation, snapshot['fallbackDone'])
    legacy = ({'key': key, 'status': 'legacy_unknown'} for key in extras)
    records = chain(evidence['records'], legacy)
    items = [_entry(store, operation, snapshot_root, owner, item, pending, done, fallback)
             for item in islice(records, offset, offset + limit)]
    known = {item['key'] for item in evidence['records']}
    return {'total': len(evidence['records']) + len(extras), 'offset': offset, 'limit': limit, 'items': items,
            'notInJournalPending': len(pending - known), 'notInJournalDone': len((done | fallback) - known)}


def compare(store, manager, operation, epoch, generation, key, evidence_root, inbox_wrapper, *, offset=0, limit=100):
    """Report journal-only evidence while keeping target intake and dispatch fenced."""
    bot, owner = store.bot, manager.root_uid
    if (os.geteuid() != 0 or owner != 0 or store.owner != owner or type(offset) is not int or type(limit) is not int
            or not 0 <= offset <= MAX_RECORDS + MAX_PENDING + MAX_DONE or not 1 <= limit <= 100):
        raise ValueError('invalid journal reconciliation request')
    with control_lock(bot, root=manager.state_root, owner=owner):
        operation_lock = manager._operation_lock(bot, blocking=False)
        try:
            current = manager.state(bot)
            if current['state'] != 'stopped' or not current['draining'] or current['publicRoute'] != 'disabled':
                raise RuntimeError('target must remain stopped before journal reconciliation')
            with manager._wait_for_drain(bot, 0), intake_lock(bot, store.root, exclusive=True, owner=owner):
                if not paused(bot, store.root, owner=owner):
                    raise RuntimeError('target update intake must remain paused')
                dispatch = dispatch_lock(store)
                if dispatch is None:
                    raise RuntimeError('target update dispatcher is busy')
                try:
                    _read_fence(manager, bot, epoch, operation)
                    signed = sign_captured(bot, operation, epoch, generation, key, inbox_wrapper, owner=owner)
                    evidence = verify(evidence_root, bot, operation, epoch, generation, key, owner=owner)
                    if not hmac.compare_digest(evidence['inboxDigest'], signed['digest']):
                        raise ValueError('journal evidence belongs to a different inbox snapshot')
                    snapshot_root = os.path.join(inbox_wrapper, 'snapshot')
                    snapshot = scan(snapshot_root, owner)
                    if not hmac.compare_digest(snapshot['digest'], signed['digest']):
                        raise ValueError('captured inbox changed during reconciliation')
                    if store.db.in_transaction:
                        raise RuntimeError('target inbox already has a transaction')
                    store.db.execute('BEGIN')
                    try:
                        imported(store, operation, epoch, signed)
                        report = _report(store, operation, snapshot_root, owner, snapshot, evidence, offset, limit)
                    finally:
                        store.db.execute('ROLLBACK')
                    if scan(snapshot_root, owner)['digest'] != signed['digest']:
                        raise ValueError('captured inbox changed during reconciliation')
                    return dict(report, botId=bot, operationId=operation, epoch=epoch, generation=generation,
                                sourceScope='journal_only', sourceComplete=False, executionDrained='unknown', safeToActivate=False)
                finally:
                    os.close(dispatch)
        finally:
            os.close(operation_lock)
