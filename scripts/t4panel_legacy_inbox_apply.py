#!/usr/bin/env python3
"""Atomically add an authenticated offline legacy inbox to an empty target inbox."""
import base64
import hashlib
import hmac
from itertools import zip_longest
import secrets

from t4panel_legacy_inbox_scan import read_fallback, read_pending, scan
from t4panel_update_store import MAX_BYTES, MAX_ROWS


def _fallback_table(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                      "AND name='legacy_inbox_fallback_receipts'").fetchone() is not None


def _verify_fallbacks(db, operation, expected):
    rows = (db.execute('SELECT marker_name,marker_base64,operation_id FROM legacy_inbox_fallback_receipts '
                       'ORDER BY marker_name') if _fallback_table(db) else ())
    for row, item in zip_longest(rows, expected):
        if row is None or item is None:
            raise ValueError('legacy fallback records changed after import')
        name, size, digest = item
        try:
            body = base64.b64decode(row[1], validate=True)
        except (ValueError, TypeError) as error:
            raise ValueError('invalid stored legacy fallback marker') from error
        if (row[0] != name or row[2] != operation or len(body) != size
                or not hmac.compare_digest(hashlib.sha256(body).hexdigest(), digest)):
            raise ValueError('legacy fallback marker changed after import')


def _existing(db, bot, operation, epoch, tag, digest, fallback):
    db.execute('''CREATE TABLE IF NOT EXISTS legacy_inbox_imports (
        bot_id TEXT NOT NULL, operation_id TEXT PRIMARY KEY, epoch INTEGER NOT NULL,
        source_tag TEXT NOT NULL, source_digest TEXT NOT NULL,
        pending_count INTEGER NOT NULL, done_count INTEGER NOT NULL, overlap_count INTEGER NOT NULL
    )''')
    row = db.execute('SELECT bot_id,epoch,source_tag,source_digest,pending_count,done_count,overlap_count '
                     'FROM legacy_inbox_imports WHERE operation_id=?', (operation,)).fetchone()
    if row is not None:
        if (row[0] != bot or row[1] != epoch or not hmac.compare_digest(row[2], tag)
                or not hmac.compare_digest(row[3], digest)):
            raise ValueError('legacy inbox operation conflicts with a prior import')
        _verify_fallbacks(db, operation, fallback)
        return {'pending': row[4], 'unverifiedDone': row[5], 'overlap': row[6], 'fallbackDone': len(fallback)}
    if db.execute('SELECT 1 FROM legacy_inbox_imports LIMIT 1').fetchone() is not None:
        raise ValueError('target inbox already has a legacy import')
    for table in ('updates', 'receipts', 'update_attempts'):
        if db.execute('SELECT 1 FROM ' + table + ' LIMIT 1').fetchone() is not None:
            raise ValueError('target inbox is not empty')
    if _fallback_table(db) and db.execute('SELECT 1 FROM legacy_inbox_fallback_receipts LIMIT 1').fetchone():
        raise ValueError('target inbox already has legacy fallback records')
    return None


def _insert_fallbacks(db, operation, entries, root, owner):
    if not entries:
        return
    db.execute('''CREATE TABLE IF NOT EXISTS legacy_inbox_fallback_receipts (
        marker_name TEXT PRIMARY KEY, operation_id TEXT NOT NULL, marker_base64 TEXT NOT NULL
    )''')
    for name, size, digest in entries:
        body = read_fallback(root, name, owner)
        if len(body) != size or not hmac.compare_digest(hashlib.sha256(body).hexdigest(), digest):
            raise ValueError('legacy fallback marker changed during import')
        db.execute('INSERT INTO legacy_inbox_fallback_receipts VALUES(?,?,?)',
                   (name, operation, base64.b64encode(body).decode('ascii')))


def _insert_pending(store, snapshot, root, owner, now):
    db, total = store.db, 0
    if len(snapshot['pending']) > MAX_ROWS:
        raise ValueError('legacy inbox exceeds the target row limit')
    for update_id, expected_size, expected_hash in snapshot['pending']:
        payload, size, content_hash = read_pending(root, update_id, owner)
        if size != expected_size or not hmac.compare_digest(content_hash, expected_hash):
            raise ValueError('legacy inbox changed during import')
        verified_id, content = store._payload(payload)
        if verified_id != update_id:
            raise ValueError('legacy update ID changed during import')
        total += len(content.encode('utf-8'))
        if total > MAX_BYTES:
            raise ValueError('legacy inbox exceeds the target byte limit')
        lease = secrets.token_hex(16)
        db.execute("INSERT INTO updates(update_id,payload,state,lease_id,lease_until,received_at) "
                   "VALUES(?,?,'leased',?,0,?)", (update_id, content, lease, now))
        db.execute('INSERT INTO update_attempts(update_id,lease_id,started_at) VALUES(?,?,?)',
                   (update_id, lease, now))


def apply(store, operation, epoch, tag, root, snapshot, owner):
    """Never acknowledge or dispatch imported work; pending attempts are uncertain."""
    db, now = store.db, int(store.clock())
    if not 0 <= now <= 9223372036854775807:
        raise ValueError('invalid legacy inbox import time')
    db.execute('BEGIN IMMEDIATE')
    try:
        previous = _existing(db, store.bot, operation, epoch, tag, snapshot['digest'], snapshot['fallbackDone'])
        if previous is not None:
            db.execute('COMMIT')
            return dict(previous, alreadyApplied=True)
        _insert_pending(store, snapshot, root, owner, now)
        pending = {entry[0] for entry in snapshot['pending']}
        done = {entry[0] for entry in snapshot['done']}
        done_only = done - pending
        db.executemany('INSERT INTO receipts(update_id,completed_at,payload_hash) VALUES(?,?,NULL)',
                       ((update_id, now) for update_id in sorted(done_only)))
        _insert_fallbacks(db, operation, snapshot['fallbackDone'], root, owner)
        if scan(root, owner)['digest'] != snapshot['digest']:
            raise ValueError('legacy inbox changed during import')
        result = {'pending': len(pending), 'unverifiedDone': len(done_only), 'overlap': len(done & pending),
                  'fallbackDone': len(snapshot['fallbackDone'])}
        db.execute('INSERT INTO legacy_inbox_imports VALUES(?,?,?,?,?,?,?,?)',
                   (store.bot, operation, epoch, tag, snapshot['digest'], result['pending'],
                    result['unverifiedDone'], result['overlap']))
        db.execute('COMMIT')
        return dict(result, alreadyApplied=False)
    except BaseException:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise
