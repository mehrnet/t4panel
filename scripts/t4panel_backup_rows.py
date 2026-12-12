#!/usr/bin/env python3
"""Summarize exact per-table row counts without retaining table names."""
import hashlib
import re
import subprocess
import time

from t4panel_backup_manifest import DATABASE

MAX_TABLES = 5000
MAX_COUNT = (1 << 64) - 1
TIMEOUT = 300
HEX = re.compile(rb'(?:[0-9A-F]{2})+\Z', re.ASCII)
DIGEST = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)


def checked_names(names):
    if not isinstance(names, (list, tuple)) or len(names) > MAX_TABLES:
        raise ValueError('invalid database table inventory')
    result = []
    for name in names:
        if not isinstance(name, str) or not name or '\0' in name or len(name.encode('utf-8')) > 256:
            raise ValueError('invalid database table name')
        result.append(name)
    if len(set(result)) != len(result):
        raise ValueError('duplicate database table')
    return result


def summarize(records):
    if not isinstance(records, list) or len(records) > MAX_TABLES:
        raise ValueError('invalid database row inventory')
    if any(not isinstance(entry, tuple) or len(entry) != 2 or type(entry[1]) is not int
           or not 0 <= entry[1] <= MAX_COUNT for entry in records):
        raise ValueError('invalid database row count')
    names = checked_names([entry[0] for entry in records])
    total = sum(entry[1] for entry in records)
    if total > MAX_COUNT:
        raise ValueError('database row count exceeds limit')
    digest = hashlib.sha256()
    for name, count in sorted(zip(names, (entry[1] for entry in records)), key=lambda entry: entry[0].encode('utf-8')):
        raw = name.encode('utf-8')
        digest.update(len(raw).to_bytes(2, 'big') + raw + count.to_bytes(8, 'big'))
    return {'sha256': digest.hexdigest(), 'tables': len(records), 'rows': total}


def validate(value, expected_tables):
    if (not isinstance(value, dict) or set(value) != {'sha256', 'tables', 'rows'}
            or not isinstance(value['sha256'], str) or not DIGEST.fullmatch(value['sha256'])
            or type(value['tables']) is not int or value['tables'] != expected_tables
            or type(value['rows']) is not int or not 0 <= value['rows'] <= MAX_COUNT):
        raise ValueError('invalid database row summary')
    return value


def tables(client, database):
    if not isinstance(database, str) or not DATABASE.fullmatch(database):
        raise ValueError('invalid database identity')
    query = ("SELECT 't4panel-schema-present' FROM information_schema.SCHEMATA WHERE BINARY SCHEMA_NAME = BINARY '" +
             database + "'; SELECT HEX(TABLE_NAME) FROM information_schema.TABLES WHERE BINARY TABLE_SCHEMA = BINARY '" +
             database + "' AND TABLE_TYPE='BASE TABLE' ORDER BY BINARY TABLE_NAME LIMIT 5001")
    result = subprocess.run(client + ['-e', query], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=30, check=False)
    lines = result.stdout.splitlines()
    if (result.returncode or len(result.stdout) > 3 * 1024 * 1024 or not lines
            or lines[0] != b't4panel-schema-present' or len(lines) > MAX_TABLES + 1):
        raise ValueError('database table inventory failed')
    try:
        if any(not HEX.fullmatch(line) or len(line) > 512 for line in lines[1:]):
            raise ValueError('invalid database table inventory')
        return checked_names([bytes.fromhex(line.decode('ascii')).decode('utf-8') for line in lines[1:]])
    except (UnicodeError, ValueError) as error:
        raise ValueError('invalid database table inventory') from error


def read(client, database, names, *, timeout=TIMEOUT):
    if not isinstance(database, str) or not DATABASE.fullmatch(database) or not 0 < timeout <= TIMEOUT:
        raise ValueError('invalid database row inventory request')
    names = checked_names(names)
    deadline, result = time.monotonic() + timeout, []
    for offset in range(0, len(names), 25):
        batch = names[offset:offset + 25]
        query = ' UNION ALL '.join(
            "SELECT '" + name.encode('utf-8').hex().upper() + "', COUNT(*) FROM `" + database + "`.`" +
            name.replace('`', '``') + '`' for name in batch) + ';\n'
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('database row inventory timed out')
        response = subprocess.run(client, input=query.encode('utf-8'), stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, timeout=min(remaining, 30), check=False)
        lines = response.stdout.splitlines()
        if response.returncode or len(response.stdout) > 32 * 1024 or len(lines) != len(batch):
            raise RuntimeError('database row inventory failed')
        expected = {name.encode('utf-8').hex().upper().encode('ascii'): name for name in batch}
        for line in lines:
            name, separator, count = line.partition(b'\t')
            if (not separator or name not in expected
                    or not count.isascii() or not count.isdigit() or len(count) > 20):
                raise ValueError('invalid database row inventory result')
            result.append((expected.pop(name), int(count)))
        if expected:
            raise ValueError('database row inventory is incomplete')
    return summarize(result)
