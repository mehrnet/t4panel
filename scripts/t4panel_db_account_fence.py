#!/usr/bin/env python3
"""Fence two dedicated test-bot database accounts, without claiming schema ownership.

Only a caller holding the bot's runtime and agent-write fences may invoke this
candidate. Other database users, events and privileged writers are not fenced.
It has no live endpoint and never unlocks an account.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re

import t4panel_database_credential_sql as sql
import t4panel_db_account_fence_journal as journal
import t4panel_db_account_fence_server as server
import t4panel_db_account_fence_sql as mutation
from t4panel_db_panel_binding import BoundPanel
from t4panel_db_runtime_binding import BoundRuntime
from t4panel_backup_manifest import DATABASE
from t4panel_lifecycle import checked_bot

OPERATION = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)


def checked_accounts(bot, accounts, *, registered_panel=False, registered_runtime=False):
    if not isinstance(accounts, list) or len(accounts) != 2:
        raise ValueError('two dedicated database accounts are required')
    result = []
    for row in accounts:
        if not isinstance(row, dict) or set(row) != {'purpose', 'username', 'password'}:
            raise ValueError('invalid database account identity')
        purpose, user, password = row['purpose'], row['username'], row['password']
        suffix = {'panel': 'p', 'runtime': 'r'}.get(purpose)
        generated = bool(suffix and isinstance(user, str) and re.fullmatch(rf't4{bot}{suffix}[0-9a-f]{{12}}', user))
        registered = bool(((registered_panel and purpose == 'panel')
                           or (registered_runtime and purpose == 'runtime')) and isinstance(user, str)
                          and re.fullmatch(r'[A-Za-z0-9_]{1,80}', user)
                          and user.lower() not in ('root', 'mysql', 'mariadb', 'mariadb_sys', 'admin'))
        if (not (generated or registered)
                or not isinstance(password, str) or not re.fullmatch(r'[0-9a-f]{64}', password)):
            raise ValueError('invalid dedicated database account')
        result.append(dict(row))
    result.sort(key=lambda row: row['purpose'])
    if ({row['purpose'] for row in result} != {'panel', 'runtime'}
            or len({row['username'] for row in result}) != 2):
        raise ValueError('duplicate database account purpose')
    return result


def verify_panel(bot, socket, database, accounts, panel):
    if panel is None:
        return
    selected = next(row for row in accounts if row['purpose'] == 'panel')
    if (type(panel) is not BoundPanel or panel.bot != bot or panel.socket != str(socket)
            or panel.database != database or panel.user != selected['username']
            or panel.users != frozenset(row['username'] for row in accounts)
            or not hmac.compare_digest(panel.password, selected['password'])):
        raise ValueError('registered panel identity does not match the fence')
    panel.verify()


def verify_runtime(bot, socket, database, accounts, panel, runtime):
    if runtime is None:
        return
    selected = next(row for row in accounts if row['purpose'] == 'runtime')
    if (type(runtime) is not BoundRuntime or type(panel) is not BoundPanel or runtime.bot != bot
            or runtime.socket != str(socket) or runtime.database != database
            or runtime.user != selected['username'] or runtime.users != panel.users
            or not hmac.compare_digest(runtime.password, selected['password'])):
        raise ValueError('runtime config identity does not match the fence')
    runtime.verify()


def digest(lines):
    return hashlib.sha256(json.dumps(sorted(lines), separators=(',', ':')).encode()).hexdigest()


def account_state(socket, user):
    rows = sql.command(socket, "SELECT Host, COALESCE(JSON_UNQUOTE(JSON_EXTRACT(Priv, '$.account_locked')), 'false') "
                       f"FROM mysql.global_priv WHERE BINARY User=BINARY '{user}' ORDER BY BINARY Host")
    if rows not in (['localhost\ttrue'], ['localhost\tfalse']):
        raise ValueError('database account is missing, ambiguous or has another host')
    return rows[0].endswith('\ttrue')


def grants(socket, accounts):
    result = {}
    for row in accounts:
        result[row['purpose']] = digest(sql.command(socket, f"SHOW GRANTS FOR '{row['username']}'@'localhost'"))
    return result, digest(sql.command(socket, 'SHOW GRANTS FOR PUBLIC'))


def guard(socket, identity, root, root_fd, confirm):
    if server.identity(socket) != identity:
        raise RuntimeError('database server identity changed')
    journal.verify_root(root, root_fd)
    confirm()


def snapshot(bot, operation, socket, identity, database, accounts):
    account_grants, public_grants = grants(socket, accounts)
    return {'schema': 1, 'botId': bot, 'operation': operation, 'socket': str(socket),
            'server': identity, 'database': database,
            'accounts': [{'purpose': row['purpose'], 'username': row['username']} for row in accounts],
            'grantHashes': account_grants, 'publicGrantsHash': public_grants, 'stage': 'prepared'}


def verify_record(record, expected):
    if (not isinstance(record, dict) or set(record) != set(expected)
            or type(record.get('schema')) is not int or record.get('schema') != 1
            or not isinstance(record.get('server'), dict)
            or set(record['server']) != set(expected['server'])
            or any(type(value) is not int for value in record['server'].values())
            or record.get('stage') not in ('prepared', 'fenced')):
        raise ValueError('invalid database fence journal')
    if {**record, 'stage': 'prepared'} != expected:
        raise ValueError('database fence belongs to another operation or identity')


def active_sessions(socket, user):
    rows = sql.command(socket, "SELECT COUNT(*) FROM information_schema.PROCESSLIST "
                       f"WHERE BINARY USER=BINARY '{user}'")
    if len(rows) != 1 or not rows[0].isascii() or not rows[0].isdigit():
        raise ValueError('invalid database session count')
    return int(rows[0])


def drain(socket, bot, operation, user, panel, runtime):
    if not account_state(socket, user):
        mutation.run(socket, bot, operation, user, 'lock', panel=panel, runtime=runtime)
    if not account_state(socket, user):
        raise RuntimeError('database account was not locked')
    mutation.run(socket, bot, operation, user, 'kill', panel=panel, runtime=runtime)
    if active_sessions(socket, user) != 0 or not account_state(socket, user):
        raise RuntimeError('database account still has active sessions')


def verify(bot, operation, socket, database, accounts, root, *, confirm, panel=None, runtime=None):
    """Check a completed account fence without changing accounts or sessions."""
    checked_bot(bot)
    if (os.geteuid() != 0 or not isinstance(operation, str) or not OPERATION.fullmatch(operation)
            or not isinstance(database, str) or not DATABASE.fullmatch(database) or not callable(confirm)):
        raise ValueError('invalid database account fence request')
    accounts, socket = checked_accounts(bot, accounts, registered_panel=panel is not None,
                                       registered_runtime=runtime is not None), Path(socket)
    verify_panel(bot, socket, database, accounts, panel)
    verify_runtime(bot, socket, database, accounts, panel, runtime)
    identity, root_fd = server.identity(socket), journal.open_root(root)
    try:
        lock_fd = journal.lock(root_fd, bot, create=False)
        try:
            guard(socket, identity, root, root_fd, confirm)
            if not sql.exists(socket, database):
                raise ValueError('database binding does not exist')
            expected = snapshot(bot, operation, socket, identity, database, accounts)
            record = journal.read(root_fd, bot)
            verify_record(record, expected)
            if record['stage'] != 'fenced':
                raise RuntimeError('database account fence is incomplete')
            if mutation.pending(socket, bot, operation):
                raise RuntimeError('database fence has an unfinished administrative command')
            for row in accounts:
                if not account_state(socket, row['username']) or active_sessions(socket, row['username']) != 0:
                    raise RuntimeError('database account fence is no longer active')
            guard(socket, identity, root, root_fd, confirm)
            verify_panel(bot, socket, database, accounts, panel)
            verify_runtime(bot, socket, database, accounts, panel, runtime)
            if snapshot(bot, operation, socket, identity, database, accounts) != expected:
                raise ValueError('database account grants changed')
            return {'botId': bot, 'operation': operation, 'accountsFenced': 2,
                    'schemaFenced': False, 'safeToActivate': False}
        finally:
            os.close(lock_fd)
    finally:
        os.close(root_fd)


def fence(bot, operation, socket, database, accounts, root, *, confirm, panel=None, runtime=None):
    """Lock and drain exactly the supplied dedicated accounts; retain intent on failure."""
    checked_bot(bot)
    if (os.geteuid() != 0 or not isinstance(operation, str) or not OPERATION.fullmatch(operation)
            or not isinstance(database, str) or not DATABASE.fullmatch(database) or not callable(confirm)):
        raise ValueError('invalid database account fence request')
    accounts = checked_accounts(bot, accounts, registered_panel=panel is not None,
                                registered_runtime=runtime is not None)
    socket = Path(socket)
    verify_panel(bot, socket, database, accounts, panel)
    verify_runtime(bot, socket, database, accounts, panel, runtime)
    identity = server.identity(socket)
    root_fd = journal.open_root(root)
    try:
        lock_fd = journal.lock(root_fd, bot)
        try:
            guard(socket, identity, root, root_fd, confirm)
            if not sql.exists(socket, database):
                raise ValueError('database binding does not exist')
            expected = snapshot(bot, operation, socket, identity, database, accounts)
            record = journal.read(root_fd, bot)
            if record is None:
                for row in accounts:
                    if account_state(socket, row['username']):
                        raise ValueError('database account was already locked')
                    sql.verify(socket, database, row['username'], row['password'])
                guard(socket, identity, root, root_fd, confirm)
                if snapshot(bot, operation, socket, identity, database, accounts) != expected:
                    raise ValueError('database account grants changed')
                journal.write(root_fd, bot, expected, first=True)
                record = expected
            verify_record(record, expected)
            if mutation.pending(socket, bot, operation):
                raise RuntimeError('database fence has an unfinished administrative command')
            for row in accounts:
                guard(socket, identity, root, root_fd, confirm)
                if record['stage'] == 'fenced' and not account_state(socket, row['username']):
                    raise RuntimeError('completed database account fence was removed')
                drain(socket, bot, operation, row['username'], panel, runtime)
            guard(socket, identity, root, root_fd, confirm)
            verify_panel(bot, socket, database, accounts, panel)
            verify_runtime(bot, socket, database, accounts, panel, runtime)
            if mutation.pending(socket, bot, operation):
                raise RuntimeError('database fence has an unfinished administrative command')
            if snapshot(bot, operation, socket, identity, database, accounts) != expected:
                raise ValueError('database account grants changed')
            if record['stage'] != 'fenced':
                journal.write(root_fd, bot, {**expected, 'stage': 'fenced'})
            return {'botId': bot, 'operation': operation, 'accountsFenced': 2,
                    'schemaFenced': False, 'safeToActivate': False}
        finally:
            os.close(lock_fd)
    finally:
        os.close(root_fd)
