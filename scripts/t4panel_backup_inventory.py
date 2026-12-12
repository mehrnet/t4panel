#!/usr/bin/env python3
"""Bound and summarize database object names for an isolated backup restore."""
import hashlib
import re
import subprocess

from t4panel_backup_manifest import DATABASE

KINDS = ('baseTables', 'events', 'functions', 'procedures', 'sequences', 'triggers', 'views')
MAX_OBJECTS = 20000
MAX_OUTPUT = 12 * 1024 * 1024
HEX = re.compile(rb'(?:[0-9A-F]{2})+\Z', re.ASCII)
DIGEST = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)


def summarize(output):
    if not isinstance(output, bytes) or len(output) > MAX_OUTPUT:
        raise ValueError('database object inventory exceeds its size limit')
    lines = output.splitlines()
    if len(lines) > MAX_OBJECTS:
        raise ValueError('database object inventory exceeds its count limit')
    records, counts = set(), {kind: 0 for kind in KINDS}
    for line in lines:
        kind, separator, name = line.partition(b'\t')
        try:
            label = kind.decode('ascii')
            if not separator or label not in counts or not HEX.fullmatch(name) or len(name) > 512:
                raise ValueError('invalid database object inventory')
            decoded = bytes.fromhex(name.decode('ascii'))
            decoded.decode('utf-8')
        except (UnicodeError, ValueError) as error:
            raise ValueError('invalid database object inventory') from error
        if not decoded or b'\0' in decoded or (kind, decoded) in records:
            raise ValueError('duplicate or invalid database object')
        records.add((kind, decoded))
        counts[label] += 1
    digest = hashlib.sha256()
    for kind, name in sorted(records):
        digest.update(kind + b'\0' + name + b'\0')
    return {'sha256': digest.hexdigest(), 'counts': counts}


def validate(value, base_table_count):
    if (not isinstance(value, dict) or set(value) != {'sha256', 'counts'}
            or not isinstance(value['sha256'], str) or not DIGEST.fullmatch(value['sha256'])
            or not isinstance(value['counts'], dict) or set(value['counts']) != set(KINDS)
            or any(type(count) is not int or count < 0 for count in value['counts'].values())
            or sum(value['counts'].values()) > MAX_OBJECTS
            or value['counts']['baseTables'] != base_table_count):
        raise ValueError('invalid database object summary')
    return value


def read(client, database):
    if not isinstance(database, str) or not DATABASE.fullmatch(database):
        raise ValueError('invalid database identity')
    scoped = " WHERE BINARY {field} = BINARY '" + database + "'"
    def select(kind, name, table, field, extra=''):
        return (f"SELECT '{kind}' AS kind, HEX({name}) AS name FROM information_schema.{table}"
                + scoped.format(field=field) + extra)
    statements = (
        select('baseTables', 'TABLE_NAME', 'TABLES', 'TABLE_SCHEMA', " AND TABLE_TYPE='BASE TABLE'"),
        select('views', 'TABLE_NAME', 'TABLES', 'TABLE_SCHEMA', " AND TABLE_TYPE='VIEW'"),
        select('sequences', 'TABLE_NAME', 'TABLES', 'TABLE_SCHEMA', " AND TABLE_TYPE='SEQUENCE'"),
        select('unsupported', 'TABLE_NAME', 'TABLES', 'TABLE_SCHEMA',
               " AND TABLE_TYPE NOT IN ('BASE TABLE','VIEW','SEQUENCE')"),
        select('triggers', 'TRIGGER_NAME', 'TRIGGERS', 'TRIGGER_SCHEMA'),
        select('procedures', 'ROUTINE_NAME', 'ROUTINES', 'ROUTINE_SCHEMA', " AND ROUTINE_TYPE='PROCEDURE'"),
        select('functions', 'ROUTINE_NAME', 'ROUTINES', 'ROUTINE_SCHEMA', " AND ROUTINE_TYPE='FUNCTION'"),
        select('events', 'EVENT_NAME', 'EVENTS', 'EVENT_SCHEMA'),
    )
    query = 'SELECT kind, name FROM (' + ' UNION ALL '.join(statements) + f') AS inventory LIMIT {MAX_OBJECTS + 1}'
    result = subprocess.run(client + ['-e', query], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=30, check=False)
    if result.returncode:
        raise RuntimeError('database object inventory failed')
    return summarize(result.stdout)
