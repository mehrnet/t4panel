#!/usr/bin/env python3
"""Rehearse crash recovery of an atomic exchange on synthetic files."""
import ctypes
import fcntl
import os
from pathlib import Path
import pwd
import select
import signal
import subprocess
import sys
import time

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


def wait_holder(pid):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        observed, status = os.waitpid(pid, os.WNOHANG)
        if observed:
            return os.waitstatus_to_exitcode(status)
        time.sleep(0.05)
    raise TimeoutError('synthetic lease holder did not exit')


def pending_writer(path):
    code = '''import os,sys
print('starting',flush=True)
try:
    fd=os.open(sys.argv[1],os.O_WRONLY)
    os.ftruncate(fd,0)
    os.write(fd,b'late-write')
    os.close(fd)
    print('written',flush=True)
except PermissionError:
    print('denied',flush=True)
'''
    child = subprocess.Popen(['/usr/sbin/runuser', '-u', 'nobody', '--', sys.executable, '-c', code, str(path)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if not select.select([child.stdout], [], [], 5)[0] or child.stdout.readline().strip() != 'starting':
        child.kill()
        child.wait(timeout=5)
        raise RuntimeError('synthetic waiting writer did not start')
    return child


def pending_files(root):
    tree, stage = root / 'pending-tree', root / 'pending-stage'
    tree.mkdir(mode=0o755)
    stage.mkdir(mode=0o700)
    live, backup = tree / 'config.php', stage / 'config.php'
    live.write_text('synthetic original')
    backup.write_text('synthetic replacement')
    user = pwd.getpwnam('nobody')
    os.chown(live, user.pw_uid, user.pw_gid)
    live.chmod(0o600)
    backup.chmod(0o600)
    return live, backup


def start_holder(live, backup):
    acknowledge, ready = os.pipe()
    go, trigger = os.pipe()
    holder = os.fork()
    if holder == 0:
        try:
            os.close(acknowledge)
            os.close(trigger)
            fd = os.open(live, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
            fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)
            os.write(ready, b'R')
            if os.read(go, 1) != b'G' or signal.sigtimedwait({signal.SIGIO}, 5) is None:
                os._exit(74)
            exchange(live, backup)
            os._exit(73)
        except BaseException:
            os._exit(74)
    os.close(ready)
    os.close(go)
    return holder, acknowledge, trigger


def writer_result(writer, live, backup):
    output, error = writer.communicate(timeout=5)
    assert writer.returncode == 0 and not error
    result = output.strip()
    if result == 'written' and backup.read_text() == 'late-write':
        return 'staged-original'
    if result == 'written' and live.read_text() == 'late-write':
        return 'replacement'
    if result == 'denied':
        assert live.read_text() == 'synthetic replacement' and backup.read_text() == 'synthetic original'
        return 'denied'
    raise AssertionError('unaccounted synthetic waiting writer')


def pending_exchange(root):
    live, backup = pending_files(root)
    holder, acknowledge, trigger = start_holder(live, backup)
    writer = None
    try:
        assert select.select([acknowledge], [], [], 5)[0] and os.read(acknowledge, 1) == b'R'
        writer = pending_writer(live)
        os.write(trigger, b'G')
        status = wait_holder(holder)
        holder = None
        assert status == 73
        outcome = writer_result(writer, live, backup)
        writer = None
        return outcome
    finally:
        os.close(acknowledge)
        os.close(trigger)
        if writer is not None:
            writer.kill()
            writer.wait(timeout=5)
        if holder is not None:
            try:
                os.kill(holder, signal.SIGKILL)
                os.waitpid(holder, 0)
            except (ProcessLookupError, ChildProcessError):
                pass
