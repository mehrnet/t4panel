#!/usr/bin/env python3
"""Bound administrative SQL to a fence operation and its calling process."""
import ctypes
import errno
import os
import re
import signal
import stat
import subprocess
import sys

import t4panel_database_credential_sql as sql
from t4panel_db_panel_binding import BoundPanel
from t4panel_db_runtime_binding import BoundRuntime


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
    result = subprocess.run(['/usr/bin/python3', __file__, '--client', str(parent), str(socket)],
                            input=statement.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=15, check=False,
                            env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    if result.returncode:
        raise RuntimeError('database fence administrative command failed')


def run(socket, bot, operation, user, action, *, panel=None, runtime=None):
    tag = marker(bot, operation)
    generated = isinstance(user, str) and re.fullmatch(rf't4{bot}[pr][0-9a-f]{{12}}', user)
    registered = (type(panel) is BoundPanel and panel.bot == bot and panel.user == user
                  and panel.socket == str(socket) and isinstance(user, str)
                  and re.fullmatch(r'[A-Za-z0-9_]{1,80}', user)
                  and user.lower() not in ('root', 'mysql', 'mariadb', 'mariadb_sys', 'admin'))
    configured = (type(panel) is BoundPanel and type(runtime) is BoundRuntime and panel.bot == bot
                  and panel.socket == str(socket) and panel.database == runtime.database and runtime.bot == bot
                  and runtime.user == user and runtime.socket == str(socket) and runtime.users == panel.users
                  and isinstance(user, str) and re.fullmatch(r'[A-Za-z0-9_]{1,80}', user)
                  and user.lower() not in ('root', 'mysql', 'mariadb', 'mariadb_sys', 'admin'))
    if not (generated or registered or configured) or action not in ('lock', 'kill'):
        raise ValueError('invalid database fence account')
    if not generated:
        panel.verify()
        if configured:
            runtime.verify()
    statement = f"ALTER USER '{user}'@'localhost' ACCOUNT LOCK" if action == 'lock' else f"KILL USER '{user}'"
    _execute(socket, tag + ' ' + statement + ';')


def _client():
    if (len(sys.argv) != 4 or sys.argv[1] != '--client' or not sys.argv[2].isascii()
            or not sys.argv[2].isdigit() or not sys.argv[3].startswith('/') or '\0' in sys.argv[3]):
        raise ValueError('invalid database fence client invocation')
    _parent_death(int(sys.argv[2]))
    binary = '/usr/bin/mariadb'
    info = os.stat(binary)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
            or info.st_mode & (0o022 | stat.S_ISUID | stat.S_ISGID)):
        raise ValueError('unsafe database client')
    try:
        capability = os.getxattr(binary, 'security.capability')
    except OSError as error:
        if error.errno != errno.ENODATA:
            raise
    else:
        if capability:
            raise ValueError('database client must not have file capabilities')
    os.execve(binary, [binary, '--no-defaults', '--protocol=socket', '--socket=' + sys.argv[3],
                       '--user=root', '--batch', '--comments', '--skip-reconnect'],
              {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})


if __name__ == '__main__':
    _client()
