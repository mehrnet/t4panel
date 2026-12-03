#!/usr/bin/env python3
"""Conservative logical comparison for offline update-inbox rollback."""
import hashlib
import json

from t4panel_update_receipts import canonical, digest

REQUIRED = {'updates', 'receipts', 'update_attempts', 'inbox_usage', 'inbox_identity'}
OPTIONAL = {'update_resolutions'}


def fingerprint(db):
    schema = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    tables = {row[1] for row in schema if row[0] == 'table'}
    if not REQUIRED <= tables or tables - REQUIRED - OPTIONAL:
        raise ValueError('unsupported update inbox schema')
    hasher = hashlib.sha256()
    for row in schema:
        hasher.update((json.dumps(list(row), separators=(',', ':'), ensure_ascii=False) + '\n').encode())
    for table in sorted(tables):
        hasher.update((table + '\n').encode())
        for row in db.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid'):
            hasher.update((json.dumps(list(row), separators=(',', ':'), ensure_ascii=False) + '\n').encode())
    return hasher.hexdigest()


def preserves(origin, target):
    """Reject rollback snapshots that omit or change any original accepted update."""
    for update_id, payload in origin.execute('SELECT update_id,payload FROM updates ORDER BY update_id'):
        original = canonical(json.loads(payload))
        current = target.execute('SELECT payload FROM updates WHERE update_id=?', (update_id,)).fetchone()
        receipt = target.execute('SELECT payload_hash FROM receipts WHERE update_id=?', (update_id,)).fetchone()
        if current is not None:
            if receipt is not None or canonical(json.loads(current[0])) != original:
                return False
        elif receipt is None or receipt[0] != digest(original):
            return False
    for update_id, payload_hash in origin.execute('SELECT update_id,payload_hash FROM receipts ORDER BY update_id'):
        receipt = target.execute('SELECT payload_hash FROM receipts WHERE update_id=?', (update_id,)).fetchone()
        queued = target.execute('SELECT 1 FROM updates WHERE update_id=?', (update_id,)).fetchone()
        if payload_hash is None or receipt is None or receipt[0] != payload_hash or queued is not None:
            return False
    return True
