#!/usr/bin/env python3
"""Rehearse crash recovery of an atomic exchange on synthetic files."""
import ctypes
import fcntl
import os
from pathlib import Path
import pwd
import subprocess
import sys

AT_FDCWD = -100
RENAME_EXCHANGE = 2


def exchange(first, second):
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(AT_FDCWD, os.fsencode(first), AT_FDCWD, os.fsencode(second), RENAME_EXCHANGE) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def denied(path):
    code = ('import os,sys\n'
            'try: os.open(sys.argv[1],os.O_RDONLY|os.O_NONBLOCK)\n'
            'except PermissionError: sys.exit(0)\n'
            'sys.exit(1)')
    result = subprocess.run(['/usr/sbin/runuser', '-u', 'nobody', '--', sys.executable, '-c', code, str(path)],
                            capture_output=True, timeout=5)
    return result.returncode == 0


def sync_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def exercise(root):
    tree, stage = root / 'exchange-tree', root / 'exchange-stage'
    tree.mkdir(mode=0o755)
    stage.mkdir(mode=0o700)
    live, backup = tree / 'config.php', stage / 'config.php'
    live.write_text('synthetic original')
    backup.write_text('synthetic replacement')
    user = pwd.getpwnam('nobody')
    os.chown(live, user.pw_uid, user.pw_gid)
    live.chmod(0o600)
    backup.chmod(0o600)
    old, new = live.stat().st_ino, backup.stat().st_ino
    sync_file(live)
    sync_file(backup)
    child = os.fork()
    if child == 0:
        try:
            fd = os.open(live, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
            fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)
            exchange(live, backup)
            if fcntl.fcntl(fd, fcntl.F_GETLEASE) != fcntl.F_WRLCK:
                os._exit(74)
            for path in (tree, stage):
                directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
                os.fsync(directory)
                os.close(directory)
            os._exit(73)
        except BaseException:
            os._exit(74)
    _, status = os.waitpid(child, 0)
    assert os.waitstatus_to_exitcode(status) == 73
    assert live.stat().st_ino == new and backup.stat().st_ino == old
    assert denied(live) and denied(backup)
    assert live.read_text() == 'synthetic replacement' and backup.read_text() == 'synthetic original'
    exchange(live, backup)
    assert live.stat().st_ino == old and backup.stat().st_ino == new
    assert live.read_text() == 'synthetic original'
