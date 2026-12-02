#!/usr/bin/env python3
"""Durable markers for update executions with potentially ambiguous outcomes."""


def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS update_attempts (
        update_id INTEGER PRIMARY KEY REFERENCES updates(update_id) ON DELETE CASCADE,
        lease_id TEXT NOT NULL,
        started_at INTEGER NOT NULL
    )''')


def mark_started(db, lease, update_id, now):
    cursor = db.execute(
        "INSERT OR IGNORE INTO update_attempts(update_id,lease_id,started_at) "
        "SELECT update_id,lease_id,? FROM updates WHERE update_id=? "
        "AND state='leased' AND lease_id=? AND lease_until>?",
        (now, update_id, lease, now))
    return cursor.rowcount == 1


def recover_unstarted(db, now):
    db.execute("UPDATE updates SET state='queued',lease_id=NULL,lease_until=NULL "
               "WHERE state='leased' AND lease_until <= ? "
               "AND NOT EXISTS (SELECT 1 FROM update_attempts WHERE update_attempts.update_id=updates.update_id)",
               (now,))


def make_uncertain(db, lease, update_id):
    cursor = db.execute("UPDATE updates SET lease_until=0 WHERE update_id=? AND state='leased' "
                        "AND lease_id=? AND EXISTS (SELECT 1 FROM update_attempts "
                        "WHERE update_attempts.update_id=updates.update_id "
                        "AND update_attempts.lease_id=updates.lease_id)", (update_id, lease))
    return cursor.rowcount == 1


def clear(db, lease, update_ids):
    marks = ','.join('?' for _ in update_ids)
    db.execute(f"DELETE FROM update_attempts WHERE lease_id=? AND update_id IN ({marks}) "
               "AND EXISTS (SELECT 1 FROM updates WHERE updates.update_id=update_attempts.update_id "
               "AND updates.state='leased' AND updates.lease_id=update_attempts.lease_id)",
               (lease, *update_ids))


def uncertain(db, now):
    rows = db.execute("SELECT updates.update_id,update_attempts.started_at FROM updates "
                      "JOIN update_attempts USING(update_id) WHERE updates.state='leased' "
                      "AND updates.lease_until<=? ORDER BY updates.update_id LIMIT 100", (now,)).fetchall()
    return [{'updateId': row[0], 'startedAt': row[1]} for row in rows]
