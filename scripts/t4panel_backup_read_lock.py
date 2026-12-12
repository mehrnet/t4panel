#!/usr/bin/env python3
"""Hold MariaDB read locks on one database's current base tables for a backup.

Callers must separately fence bot code, cron, owner writes and privileged DDL.
Checking the inventory does not detect a table created and removed between checks.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import selectors
import stat
import subprocess

from t4panel_backup_manifest import DATABASE
import t4panel_backup_inventory as objects

MAX_TABLES = 5000
MAX_METADATA = 3 * 1024 * 1024
READY = b't4panel-read-lock-ready\n'
SQL_NAME = re.compile(r'[A-Za-z0-9_]{1,64}\Z', re.ASCII)


def socket_identity(path):
    path = Path(path)
    if not path.is_absolute() or os.path.realpath(path) != str(path):
        raise ValueError('unsafe database socket path')
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode):
        raise ValueError('database socket is unavailable')
    return info.st_dev, info.st_ino


def client(socket):
    return ['/usr/bin/mariadb', '--no-defaults', '--protocol=socket', '--socket=' + str(socket),
            '--user=root', '--batch', '--raw', '--skip-column-names']


def inventory(database, socket, *, include_sequences=False):
    if not isinstance(database, str) or not DATABASE.fullmatch(database):
        raise ValueError('invalid database identity')
    types = "('BASE TABLE','SEQUENCE')" if include_sequences else "('BASE TABLE')"
    query = ("SELECT 't4panel-schema-present' FROM information_schema.SCHEMATA WHERE BINARY SCHEMA_NAME = BINARY '" +
             database + "'; SELECT HEX(TABLE_NAME) FROM information_schema.TABLES WHERE BINARY TABLE_SCHEMA = BINARY '" +
             database + "' AND TABLE_TYPE IN " + types + " ORDER BY BINARY TABLE_NAME LIMIT 5001")
    result = subprocess.run(client(socket) + ['-e', query], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=False)
    if result.returncode or len(result.stdout) > MAX_METADATA:
        raise RuntimeError('database table inventory failed')
    lines = result.stdout.splitlines()
    if not lines or lines[0] != b't4panel-schema-present':
        raise ValueError('database schema does not exist')
    try:
        names = [bytes.fromhex(line.decode('ascii')).decode('utf-8') for line in lines[1:]]
    except (ValueError, UnicodeError) as error:
        raise ValueError('invalid database table identifier') from error
    if (len(names) > MAX_TABLES or len(names) != len(set(names)) or
            any(not name or '\0' in name or len(name.encode('utf-8')) > 256 for name in names)):
        raise ValueError('database table inventory exceeds limits')
    return names


def defaults(database, socket):
    if not isinstance(database, str) or not DATABASE.fullmatch(database):
        raise ValueError('invalid database identity')
    query = ("SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME "
             "FROM information_schema.SCHEMATA WHERE BINARY SCHEMA_NAME = BINARY '" + database + "'")
    result = subprocess.run(client(socket) + ['-e', query], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=False)
    if result.returncode or len(result.stdout) > 1024:
        raise RuntimeError('database defaults query failed')
    try:
        fields = result.stdout.decode('ascii').strip().split('\t')
    except UnicodeError as error:
        raise ValueError('invalid database defaults') from error
    if len(fields) != 2 or any(not SQL_NAME.fullmatch(value) for value in fields):
        raise ValueError('invalid database defaults')
    return {'characterSet': fields[0], 'collation': fields[1]}


def quoted(value):
    return '`' + value.replace('`', '``') + '`'


def wait_ready(process, timeout):
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(timeout) or process.stdout.readline() != READY:
            raise RuntimeError('database read lock did not become ready')


def stop(process):
    if process.poll() is None:
        try:
            process.stdin.close()
            process.wait(timeout=10)
        except (BrokenPipeError, OSError, subprocess.TimeoutExpired):
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
    if process.stdin and not process.stdin.closed:
        process.stdin.close()
    if process.stdout:
        process.stdout.close()


class ReadFence:
    def __init__(self, database, socket, identity, tables, locked_tables, schema_defaults, inventory, process, timeout):
        self.database, self.socket, self.identity = database, socket, identity
        self.tables, self.process, self.timeout = tuple(tables), process, timeout
        self.locked_tables = tuple(locked_tables)
        self.defaults = schema_defaults
        self.objects = inventory

    def verify(self):
        if socket_identity(self.socket) != self.identity:
            raise RuntimeError('database socket changed during backup')
        if self.process is not None:
            if self.process.poll() is not None:
                raise RuntimeError('database read lock was lost during backup')
            try:
                self.process.stdin.write(b"SELECT 't4panel-read-lock-ready';\n")
                self.process.stdin.flush()
                wait_ready(self.process, self.timeout)
            except (BrokenPipeError, OSError) as error:
                raise RuntimeError('database read lock was lost during backup') from error
        if tuple(inventory(self.database, self.socket)) != self.tables:
            raise RuntimeError('database inventory changed during backup')
        if tuple(inventory(self.database, self.socket, include_sequences=True)) != self.locked_tables:
            raise RuntimeError('database lock inventory changed during backup')
        if defaults(self.database, self.socket) != self.defaults:
            raise RuntimeError('database defaults changed during backup')
        if objects.read(client(self.socket), self.database) != self.objects:
            raise RuntimeError('database object inventory changed during backup')


@contextmanager
def read_lock(database, socket, *, timeout=30):
    """Block writes to listed tables and recheck inventory before releasing them."""
    if (not isinstance(database, str) or not DATABASE.fullmatch(database)
            or type(timeout) not in (int, float) or not 0 < timeout <= 300):
        raise ValueError('invalid database read-lock request')
    identity = socket_identity(socket)
    tables = inventory(database, socket)
    locked_tables = inventory(database, socket, include_sequences=True)
    schema_defaults = defaults(database, socket)
    object_summary = objects.validate(objects.read(client(socket), database), len(tables))
    if len(locked_tables) != len(tables) + object_summary['counts']['sequences']:
        raise RuntimeError('database lock inventory is inconsistent')
    process = None
    try:
        if locked_tables:
            process = subprocess.Popen(client(socket) + ['--unbuffered'], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            locks = ','.join(quoted(database) + '.' + quoted(name) + ' READ' for name in locked_tables)
            process.stdin.write(('LOCK TABLES ' + locks + "; SELECT 't4panel-read-lock-ready';\n").encode())
            process.stdin.flush()
            wait_ready(process, timeout)
        fence = ReadFence(database, socket, identity, tables, locked_tables, schema_defaults,
                          object_summary, process, timeout)
        fence.verify()
        yield fence
        fence.verify()
    finally:
        if process is not None:
            stop(process)
