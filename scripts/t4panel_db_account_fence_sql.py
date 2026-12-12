#!/usr/bin/env python3
"""Bound administrative SQL to a fence operation and its calling process."""
import ctypes
import os
import re
import signal
import subprocess

import t4panel_database_credential_sql as sql


def marker(bot, operation):
    if (not isinstance(bot, str) or not re.fullmatch(r'[1-9][0-9]{0,19}', bot)
            or not isinstance(operation, str) or not re.fullmatch(r'[0-9a-f]{32}', operation)):
        raise ValueError('invalid database fence operation')
    return '/*t4panel-db-fence:' + bot + ':' + operation + '*/'


def pending(socket, bot, operation):
    tag = marker(bot, operation)
    rows = sql.command(socket, "SELECT COUNT(*) FROM information_schema.PROCESSLIST "
                       f"WHERE BINARY USER=BINARY 'root' AND BINARY LEFT(INFO,{len(tag)})=BINARY '{tag}'")
    if len(rows) != 1 or not rows[0].isascii() or not rows[0].isdigit():
        raise ValueError('invalid database fence operation count')
    return int(rows[0])


def _parent_death(expected_parent):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != expected_parent:
        os._exit(127)


def _execute(socket, statement):
    parent = os.getpid()
    result = subprocess.run(['/usr/bin/mariadb', '--no-defaults', '--protocol=socket',
                             '--socket=' + str(socket), '--user=root', '--batch'],
                            input=statement.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=15, check=False, preexec_fn=lambda: _parent_death(parent),
                            env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    if result.returncode:
        raise RuntimeError('database fence administrative command failed')


def run(socket, bot, operation, user, action):
    tag = marker(bot, operation)
    if (not isinstance(user, str) or not re.fullmatch(rf't4{bot}[pr][0-9a-f]{{12}}', user)
            or action not in ('lock', 'kill')):
        raise ValueError('invalid database fence account')
    statement = f"ALTER USER '{user}'@'localhost' ACCOUNT LOCK" if action == 'lock' else f"KILL USER '{user}'"
    _execute(socket, tag + ' ' + statement + ';')
