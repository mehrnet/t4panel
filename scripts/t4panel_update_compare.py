#!/usr/bin/env python3
"""Conservative logical comparison for offline update-inbox rollback."""
import hashlib
import json

from t4panel_update_receipts import canonical, digest

REQUIRED = {'updates', 'receipts', 'update_attempts', 'inbox_usage', 'inbox_identity'}
OPTIONAL = {'update_resolutions', 'legacy_inbox_imports', 'legacy_inbox_redeliveries',
            'legacy_inbox_fallback_receipts'}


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


def _preserves_imports(origin, target):
    has_table = lambda db: db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                      "AND name='legacy_inbox_imports'").fetchone() is not None
    if not has_table(origin):
        return True
    if not has_table(target):
        return False
    fields = ('bot_id,operation_id,epoch,source_tag,source_digest,pending_count,done_count,overlap_count')
    for row in origin.execute('SELECT ' + fields + ' FROM legacy_inbox_imports'):
        current = target.execute('SELECT ' + fields + ' FROM legacy_inbox_imports WHERE operation_id=?',
                                 (row[1],)).fetchone()
        if current is None or tuple(current) != tuple(row):
            return False
    return True


def _preserves_attempts(origin, target):
    query = ('SELECT a.update_id,a.lease_id,a.started_at,u.state,u.lease_id,u.lease_until '
             'FROM update_attempts AS a LEFT JOIN updates AS u ON u.update_id=a.update_id')
    for row in origin.execute(query):
        if row[3] != 'leased' or row[1] != row[4]:
            return False
        current = target.execute(query + ' WHERE a.update_id=?', (row[0],)).fetchone()
        if current is None or tuple(current) != tuple(row):
            return False
    return True


def _preserves_redeliveries(origin, target):
    exists = lambda db: db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                   "AND name='legacy_inbox_redeliveries'").fetchone() is not None
    if not exists(origin):
        return True
    if not exists(target):
        return False
    fields = 'update_id,completed_at,observed_at,lease_id,payload_hash'
    for row in origin.execute('SELECT ' + fields + ' FROM legacy_inbox_redeliveries'):
        current = target.execute('SELECT ' + fields + ' FROM legacy_inbox_redeliveries WHERE update_id=?',
                                 (row[0],)).fetchone()
        if current is None or tuple(current) != tuple(row):
            return False
    return True


def _preserves_fallbacks(origin, target):
    exists = lambda db: db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                   "AND name='legacy_inbox_fallback_receipts'").fetchone() is not None
    if not exists(origin):
        return True
    if not exists(target):
        return False
    for row in origin.execute('SELECT marker_name,operation_id,marker_base64 FROM legacy_inbox_fallback_receipts'):
        current = target.execute('SELECT marker_name,operation_id,marker_base64 '
                                 'FROM legacy_inbox_fallback_receipts WHERE marker_name=?', (row[0],)).fetchone()
        if current is None or tuple(current) != tuple(row):
            return False
    return True


def preserves(origin, target):
    """Reject rollback snapshots that omit or change any original accepted update."""
    if (not _preserves_imports(origin, target) or not _preserves_attempts(origin, target)
            or not _preserves_redeliveries(origin, target) or not _preserves_fallbacks(origin, target)):
        return False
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
