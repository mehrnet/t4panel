#!/usr/bin/env python3
"""Explicit first-install seal for a bot's durable update inbox."""
from contextlib import contextmanager
import fcntl
import os
import re
import stat

TOKEN = re.compile(rb'[0-9a-f]{64}\n\Z')
TABLES = {'updates', 'receipts', 'update_attempts', 'inbox_usage', 'inbox_identity'}
TRIGGERS = {'inbox_added', 'inbox_removed'}


class IdentityError(RuntimeError):
    """The inbox identity cannot be established safely."""


def database_lock(root, bot, owner, *, exclusive=False):
    path = root / f'updates-{bot}.lock'
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise IdentityError('unsafe inbox database lock')
        fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _sync_directory(root):
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def check_database(path, owner):
    flags = os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise IdentityError('unsafe update inbox database')
        os.fsync(fd)
        _sync_directory(path.parent)
    finally:
        os.close(fd)


@contextmanager
def provision_lock(root, bot, owner):
    path = root / f'provision-{bot}.lock'
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise IdentityError('unsafe inbox provisioning lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def create_database(root, bot):
    path = root / f'updates-{bot}.sqlite3'
    seal = root / f'updates-{bot}.seal'
    if os.path.lexists(seal):
        raise IdentityError('inbox seal already exists')
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        os.fsync(fd)
        _sync_directory(root)
    finally:
        os.close(fd)


def bind(db, token):
    db.execute('CREATE TABLE inbox_identity (id INTEGER PRIMARY KEY CHECK(id=1), token TEXT NOT NULL)')
    db.execute('INSERT INTO inbox_identity(id,token) VALUES(1,?)', (token,))


def initialize_usage(db):
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute('CREATE TABLE IF NOT EXISTS inbox_usage '
                   '(id INTEGER PRIMARY KEY CHECK(id=1), payload_bytes INTEGER NOT NULL '
                   'CHECK(payload_bytes>=0))')
        if db.execute('SELECT 1 FROM inbox_usage WHERE id=1').fetchone() is None:
            db.execute('INSERT INTO inbox_usage(id,payload_bytes) '
                       'SELECT 1,COALESCE(SUM(length(CAST(payload AS BLOB))),0) FROM updates')
        db.execute('CREATE TRIGGER IF NOT EXISTS inbox_added AFTER INSERT ON updates '
                   'BEGIN UPDATE inbox_usage SET payload_bytes=payload_bytes+'
                   'length(CAST(NEW.payload AS BLOB)) WHERE id=1; END')
        db.execute('CREATE TRIGGER IF NOT EXISTS inbox_removed AFTER DELETE ON updates '
                   'BEGIN UPDATE inbox_usage SET payload_bytes=payload_bytes-'
                   'length(CAST(OLD.payload AS BLOB)) WHERE id=1; END')
        db.execute('COMMIT')
    except BaseException:
        db.execute('ROLLBACK')
        raise


def publish(root, bot, token):
    path = root / f'updates-{bot}.seal'
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        content = (token + '\n').encode('ascii')
        if os.write(fd, content) != len(content):
            raise IdentityError('incomplete inbox seal')
        os.fsync(fd)
        _sync_directory(root)
    finally:
        os.close(fd)


def read(root, bot, owner):
    fd = os.open(root / f'updates-{bot}.seal', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size != 65):
            raise IdentityError('unsafe inbox seal')
        content = os.read(fd, 66)
        if not TOKEN.fullmatch(content):
            raise IdentityError('invalid inbox seal')
        return content[:-1].decode('ascii')
    finally:
        os.close(fd)


def verify(db, token):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    triggers = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    if not TABLES <= tables or not TRIGGERS <= triggers:
        raise IdentityError('inbox schema is incomplete')
    row = db.execute('SELECT token FROM inbox_identity WHERE id=1').fetchone()
    if row is None or row[0] != token:
        raise IdentityError('inbox identity does not match its seal')
    usage = db.execute('SELECT payload_bytes FROM inbox_usage WHERE id=1').fetchone()
    if usage is None or type(usage[0]) is not int or usage[0] < 0:
        raise IdentityError('inbox usage state is missing')
