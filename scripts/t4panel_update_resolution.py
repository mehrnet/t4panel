#!/usr/bin/env python3
"""Resolve an uncertain update only while the matching bot is fully fenced."""
import os

from t4panel_scheduler_control import control_lock
from t4panel_migration_fence import assert_unfenced
from t4panel_update_dispatch import _lock
import t4panel_update_receipts as receipts
from t4panel_update_store import RECEIPT_RETENTION


def _apply(store, update_id, decision):
    db, now = store.db, int(store.clock())
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute('''CREATE TABLE IF NOT EXISTS update_resolutions (
            id INTEGER PRIMARY KEY, update_id INTEGER NOT NULL,
            decision TEXT NOT NULL, resolved_at INTEGER NOT NULL, actor TEXT NOT NULL
        )''')
        row = db.execute("SELECT updates.lease_id FROM updates JOIN update_attempts USING(update_id) "
                         "WHERE updates.update_id=? AND updates.state='leased' "
                         "AND updates.lease_until<=? AND updates.lease_id=update_attempts.lease_id",
                         (update_id, now)).fetchone()
        if row is None:
            raise ValueError('update does not have an uncertain outcome')
        lease = row[0]
        if decision == 'retry':
            db.execute('DELETE FROM update_attempts WHERE update_id=? AND lease_id=?', (update_id, lease))
            db.execute("UPDATE updates SET state='queued',lease_id=NULL,lease_until=NULL "
                       "WHERE update_id=? AND lease_id=?", (update_id, lease))
        else:
            receipts.complete(db, lease, [update_id], now, RECEIPT_RETENTION)
            db.execute('DELETE FROM updates WHERE update_id=? AND lease_id=?', (update_id, lease))
        db.execute('INSERT INTO update_resolutions(update_id,decision,resolved_at,actor) VALUES(?,?,?,?)',
                   (update_id, decision, now, store.bot))
        db.execute('COMMIT')
    except BaseException:
        db.execute('ROLLBACK')
        raise
    return {'botId': store.bot, 'updateId': update_id, 'decision': decision}


def resolve(store, manager, update_id, decision, *, timeout=0):
    """Apply an explicit owner decision while lifecycle and dispatch are fenced."""
    if (type(update_id) is not int or not 0 <= update_id <= 9223372036854775807
            or decision not in ('retry', 'acknowledge') or type(timeout) not in (int, float)
            or not 0 <= timeout <= 300 or store.owner != manager.root_uid):
        raise ValueError('invalid update resolution')
    bot = store.bot
    with control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        operation = manager._operation_lock(bot, blocking=False)
        try:
            assert_unfenced(manager, bot)
            state = manager.state(bot)
            if (state['state'] != 'stopped' or not state['draining']
                    or state['publicRoute'] != 'disabled'):
                raise RuntimeError('bot must be stopped and fenced before resolution')
            with manager._wait_for_drain(bot, timeout):
                lock = _lock(store)
                if lock is None:
                    raise RuntimeError('update dispatcher is busy')
                try:
                    return _apply(store, update_id, decision)
                finally:
                    os.close(lock)
        finally:
            os.close(operation)
