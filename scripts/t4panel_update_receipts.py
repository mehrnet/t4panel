#!/usr/bin/env python3
"""Durable completed-update receipts and collision detection."""
import hashlib
import json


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
