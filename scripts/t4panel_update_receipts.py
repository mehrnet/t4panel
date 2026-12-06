#!/usr/bin/env python3
"""Durable completed-update receipts and collision detection."""
import hashlib
import json
import secrets


class ReceiptConflict(RuntimeError):
    """An update ID was reused with different or unverifiable content."""


def canonical(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False)


def digest(content):
    return hashlib.sha256(content.encode('utf-8')).hexdigest()


def initialize(db):
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute('''CREATE TABLE IF NOT EXISTS receipts (
            update_id INTEGER PRIMARY KEY, completed_at INTEGER NOT NULL, payload_hash TEXT
        )''')
        columns = {row[1] for row in db.execute('PRAGMA table_info(receipts)')}
        if 'payload_hash' not in columns:
            db.execute('ALTER TABLE receipts ADD COLUMN payload_hash TEXT')
        db.execute('CREATE INDEX IF NOT EXISTS receipts_completed ON receipts(completed_at)')
        db.execute('COMMIT')
    except BaseException:
        db.execute('ROLLBACK')
        raise


def known(db, update_id, content):
    row = db.execute('SELECT payload FROM updates WHERE update_id=?', (update_id,)).fetchone()
    if row is not None:
        if canonical(json.loads(row[0])) != content:
            raise ReceiptConflict('update ID conflicts with queued content')
        return True
    row = db.execute('SELECT payload_hash FROM receipts WHERE update_id=?', (update_id,)).fetchone()
    if row is None:
        return False
    if row[0] is None or row[0] != digest(content):
        raise ReceiptConflict('update ID conflicts with completed content')
    return True


def quarantine_redelivery(db, update_id, content, now, max_rows, max_bytes):
    """Keep an unverifiable legacy redelivery uncertain, inside the caller's transaction."""
    row = db.execute('SELECT completed_at,payload_hash FROM receipts WHERE update_id=?', (update_id,)).fetchone()
    if row is None or row[1] is not None:
        return False
    if db.execute('SELECT 1 FROM updates WHERE update_id=?', (update_id,)).fetchone() is not None:
        raise ReceiptConflict('unverified receipt conflicts with an existing update')
    usage = db.execute('SELECT payload_bytes FROM inbox_usage WHERE id=1').fetchone()
    count = db.execute('SELECT COUNT(*) FROM updates').fetchone()[0]
    if (usage is None or count >= max_rows or usage[0] + len(content.encode('utf-8')) > max_bytes
            or type(now) is not int or not 0 <= now <= 9223372036854775807):
        raise ReceiptConflict('cannot retain unverified redelivery')
    db.execute('''CREATE TABLE IF NOT EXISTS legacy_inbox_redeliveries (
        update_id INTEGER PRIMARY KEY, completed_at INTEGER NOT NULL, observed_at INTEGER NOT NULL,
        lease_id TEXT NOT NULL, payload_hash TEXT NOT NULL
    )''')
    lease = secrets.token_hex(16)
    db.execute("INSERT INTO updates(update_id,payload,state,lease_id,lease_until,received_at) "
               "VALUES(?,?,'leased',?,0,?)", (update_id, content, lease, now))
    db.execute('INSERT INTO update_attempts(update_id,lease_id,started_at) VALUES(?,?,?)', (update_id, lease, now))
    db.execute('INSERT INTO legacy_inbox_redeliveries VALUES(?,?,?,?,?)',
               (update_id, row[0], now, lease, digest(content)))
    cursor = db.execute('DELETE FROM receipts WHERE update_id=? AND payload_hash IS NULL', (update_id,))
    if cursor.rowcount != 1:
        raise ReceiptConflict('unverified receipt changed during redelivery')
    return True


def legacy_uncertain(db, update_ids):
    if not update_ids or db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                    "AND name='legacy_inbox_redeliveries'").fetchone() is None:
        return set()
    marks = ','.join('?' for _ in update_ids)
    rows = db.execute('SELECT r.update_id FROM legacy_inbox_redeliveries AS r '
                      'JOIN updates AS u ON u.update_id=r.update_id AND u.lease_id=r.lease_id '
                      f'WHERE u.state=\'leased\' AND r.update_id IN ({marks})', update_ids)
    return {row[0] for row in rows}


def complete(db, lease, update_ids, now, retention):
    # Legacy completion markers have no payload hash. Keep them until a
    # separately authorized reconciliation rather than silently accepting a
    # potentially repeated update after ordinary receipt expiry.
    db.execute('DELETE FROM receipts WHERE payload_hash IS NOT NULL AND completed_at < ?', (now - retention,))
    marks = ','.join('?' for _ in update_ids)
    rows = db.execute(f"SELECT update_id,payload FROM updates WHERE state='leased' AND lease_id=? "
                      f"AND update_id IN ({marks})", (lease, *update_ids)).fetchall()
    for row in rows:
        existing = db.execute('SELECT payload_hash FROM receipts WHERE update_id=?', (row[0],)).fetchone()
        if existing is not None and existing[0] != digest(canonical(json.loads(row[1]))):
            raise ReceiptConflict('update ID conflicts with completed content')
    db.executemany('INSERT OR IGNORE INTO receipts(update_id,completed_at,payload_hash) VALUES(?,?,?)',
                   [(row[0], now, digest(canonical(json.loads(row[1])))) for row in rows])
