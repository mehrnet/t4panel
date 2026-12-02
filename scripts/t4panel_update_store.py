#!/usr/bin/env python3
"""Durable, bot-scoped Telegram update inbox candidate."""
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sqlite3
import time

from t4panel_lifecycle import checked_bot
import t4panel_update_attempts as attempts

BOT = re.compile(r'[1-9][0-9]{0,19}\Z', re.ASCII)
MAX_PAYLOAD = 1024 * 1024
MAX_ROWS = 100_000
MAX_BYTES = 1024 * 1024 * 1024
MAX_LEASE = 300
RECEIPT_RETENTION = 30 * 24 * 60 * 60


class InboxError(RuntimeError):
    """The inbox cannot safely accept or process updates."""


def _root(root, owner=0):
    path = Path(root)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022
            or os.path.realpath(path) != str(path)):
        raise InboxError('unsafe update inbox directory')
    return path


def _database(path, owner):
    flags = os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise InboxError('unsafe update inbox database')
        os.fsync(fd)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        os.close(fd)


class UpdateStore:
    def __init__(self, bot, root, *, owner=0, clock=time.time):
        checked_bot(bot)
        self.bot = bot
        self.root = _root(root, owner)
        self.owner = owner
        self.clock = clock
        self.path = self.root / f'updates-{bot}.sqlite3'
        _database(self.path, owner)
        self.db = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        try:
            self._initialize()
        except BaseException:
            self.db.close()
            raise

    def _initialize(self):
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys = ON')
        if self.db.execute('PRAGMA journal_mode = DELETE').fetchone()[0] != 'delete':
            raise InboxError('unsupported update inbox journal mode')
        self.db.execute('PRAGMA synchronous = EXTRA')
        if self.db.execute('PRAGMA synchronous').fetchone()[0] != 3:
            raise InboxError('unsupported update inbox durability mode')
        self.db.execute('PRAGMA busy_timeout = 5000')
        self.db.execute('''CREATE TABLE IF NOT EXISTS updates (
            update_id INTEGER PRIMARY KEY,
            payload TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('queued','leased')),
            lease_id TEXT,
            lease_until INTEGER,
            received_at INTEGER NOT NULL
        )''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS receipts (
            update_id INTEGER PRIMARY KEY, completed_at INTEGER NOT NULL
        )''')
        self.db.execute('CREATE INDEX IF NOT EXISTS updates_ready ON updates(state, update_id)')
        self.db.execute('CREATE INDEX IF NOT EXISTS receipts_completed ON receipts(completed_at)')
        attempts.initialize(self.db)
        self._initialize_usage()

    def _initialize_usage(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            self.db.execute('CREATE TABLE IF NOT EXISTS inbox_usage '
                            '(id INTEGER PRIMARY KEY CHECK(id=1), payload_bytes INTEGER NOT NULL '
                            'CHECK(payload_bytes>=0))')
            if self.db.execute('SELECT 1 FROM inbox_usage WHERE id=1').fetchone() is None:
                self.db.execute('INSERT INTO inbox_usage(id,payload_bytes) '
                                'SELECT 1,COALESCE(SUM(length(CAST(payload AS BLOB))),0) FROM updates')
            self.db.execute('CREATE TRIGGER IF NOT EXISTS inbox_added AFTER INSERT ON updates '
                            'BEGIN UPDATE inbox_usage SET payload_bytes=payload_bytes+'
                            'length(CAST(NEW.payload AS BLOB)) WHERE id=1; END')
            self.db.execute('CREATE TRIGGER IF NOT EXISTS inbox_removed AFTER DELETE ON updates '
                            'BEGIN UPDATE inbox_usage SET payload_bytes=payload_bytes-'
                            'length(CAST(OLD.payload AS BLOB)) WHERE id=1; END')
            self.db.execute('COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def close(self):
        self.db.close()

    def _payload(self, payload):
        if not isinstance(payload, dict) or type(payload.get('update_id')) is not int:
            raise ValueError('Telegram update must have an integer update_id')
        if payload['update_id'] < 0 or payload['update_id'] > 9223372036854775807:
            raise ValueError('invalid Telegram update_id')
        content = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
        if len(content) > MAX_PAYLOAD:
            raise ValueError('Telegram update exceeds size limit')
        return payload['update_id'], content.decode('utf-8')

    def enqueue(self, payload):
        update_id, content = self._payload(payload)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            known = self.db.execute(
                'SELECT 1 FROM updates WHERE update_id=? UNION ALL '
                'SELECT 1 FROM receipts WHERE update_id=? LIMIT 1',
                (update_id, update_id)).fetchone()
            if known:
                self.db.execute('COMMIT')
                return False
            count = self.db.execute('SELECT COUNT(*) FROM updates').fetchone()[0]
            used = self.db.execute('SELECT payload_bytes FROM inbox_usage WHERE id=1').fetchone()
            if used is None:
                raise InboxError('Telegram update inbox usage is unavailable')
            if count >= MAX_ROWS or used[0] + len(content.encode('utf-8')) > MAX_BYTES:
                raise InboxError('Telegram update inbox is full')
            cursor = self.db.execute(
                "INSERT OR IGNORE INTO updates(update_id,payload,state,lease_id,lease_until,received_at) "
                "VALUES(?,?,'queued',NULL,NULL,?)", (update_id, content, int(self.clock())))
            inserted = cursor.rowcount == 1
            self.db.execute('COMMIT')
            return inserted
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def claim(self, limit=50, lease_seconds=60):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('invalid update batch size')
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= MAX_LEASE:
            raise ValueError('invalid update lease')
        now = int(self.clock())
        lease = secrets.token_hex(16)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            attempts.recover_unstarted(self.db, now)
            rows = self.db.execute(
                "SELECT update_id,payload FROM updates WHERE state='queued' AND NOT EXISTS "
                "(SELECT 1 FROM updates AS prior WHERE prior.state='leased' "
                "AND prior.update_id<updates.update_id) ORDER BY update_id LIMIT ?",
                (limit,)).fetchall()
            if rows:
                ids = [row['update_id'] for row in rows]
                marks = ','.join('?' for _ in ids)
                self.db.execute(f"UPDATE updates SET state='leased',lease_id=?,lease_until=? "
                                f"WHERE update_id IN ({marks})", (lease, now + lease_seconds, *ids))
            self.db.execute('COMMIT')
            return lease, [(row['update_id'], json.loads(row['payload'])) for row in rows]
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def ack(self, lease, update_ids):
        return self._lease(lease, update_ids, delete=True)

    def nack(self, lease, update_ids):
        return self._lease(lease, update_ids, delete=False)

    def mark_started(self, lease, update_id):
        self._validate_lease(lease, [update_id])
        return attempts.mark_started(self.db, lease, update_id, int(self.clock()))

    def uncertain(self):
        return attempts.uncertain(self.db, int(self.clock()))

    def has_started(self):
        return self.db.execute('SELECT 1 FROM update_attempts LIMIT 1').fetchone() is not None

    def mark_uncertain(self, lease, update_id):
        self._validate_lease(lease, [update_id])
        return attempts.make_uncertain(self.db, lease, update_id)

    def _validate_lease(self, lease, update_ids):
        if not isinstance(lease, str) or not re.fullmatch(r'[0-9a-f]{32}', lease):
            raise ValueError('invalid update lease')
        if (not isinstance(update_ids, list) or not 1 <= len(update_ids) <= 100
                or any(type(value) is not int or not 0 <= value <= 9223372036854775807
                       for value in update_ids)):
            raise ValueError('invalid leased update IDs')

    def renew(self, lease, update_ids, lease_seconds=60):
        self._validate_lease(lease, update_ids)
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= MAX_LEASE:
            raise ValueError('invalid update lease')
        now = int(self.clock())
        marks = ','.join('?' for _ in update_ids)
        cursor = self.db.execute(
            f"UPDATE updates SET lease_until=MAX(lease_until,?) WHERE state='leased' AND lease_id=? "
            f"AND lease_until>? AND update_id IN ({marks})",
            (now + lease_seconds, lease, now, *update_ids))
        return cursor.rowcount

    def _lease(self, lease, update_ids, *, delete):
        self._validate_lease(lease, update_ids)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            marks = ','.join('?' for _ in update_ids)
            if delete:
                now = int(self.clock())
                self.db.execute('DELETE FROM receipts WHERE completed_at < ?',
                                (now - RECEIPT_RETENTION,))
                self.db.execute(
                    f"INSERT OR IGNORE INTO receipts(update_id,completed_at) "
                    f"SELECT update_id,? FROM updates WHERE state='leased' AND lease_id=? "
                    f"AND update_id IN ({marks})", (now, lease, *update_ids))
                query = f"DELETE FROM updates WHERE state='leased' AND lease_id=? AND update_id IN ({marks})"
            else:
                attempts.clear(self.db, lease, update_ids)
                query = f"UPDATE updates SET state='queued',lease_id=NULL,lease_until=NULL " \
                        f"WHERE state='leased' AND lease_id=? AND update_id IN ({marks})"
            cursor = self.db.execute(query, (lease, *update_ids))
            self.db.execute('COMMIT')
            return cursor.rowcount
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def stats(self):
        row = self.db.execute("SELECT COUNT(*) total, SUM(state='queued') queued, SUM(state='leased') leased FROM updates").fetchone()
        return {'total': row['total'], 'queued': row['queued'] or 0, 'leased': row['leased'] or 0}
