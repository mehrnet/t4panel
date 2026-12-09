#!/usr/bin/env python3
"""Rehearse Linux file leases on synthetic files, never on a live bot."""
import errno
import fcntl
import json
import os
from pathlib import Path
import pwd
import select
import signal
import subprocess
import sys
import tempfile
import test_pilot_lease_acl as acl
import test_pilot_lease_exchange as exchange


def command(code, path, *, user=True):
    args = [sys.executable, '-c', code, str(path)]
    return ['/usr/sbin/runuser', '-u', 'nobody', '--', *args] if user else args


def checked_child(code, path):
    result = subprocess.run(command(code, path), capture_output=True, text=True, timeout=5)
    if result.returncode or result.stderr:
        raise RuntimeError('synthetic unprivileged process failed')
    return result.stdout.strip()


def existing_reader(fd, path):
    code = 'import os,sys; f=os.open(sys.argv[1],os.O_RDONLY); print("ready",flush=True); sys.stdin.read(); os.close(f)'
    child = subprocess.Popen(command(code, path), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    try:
        if not select.select([child.stdout], [], [], 5)[0] or child.stdout.readline().strip() != 'ready':
            raise RuntimeError('synthetic reader did not start')
        try:
            fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)
            raise AssertionError('write lease accepted an existing reader')
        except BlockingIOError as error:
            if error.errno != errno.EAGAIN:
                raise
    finally:
        child.stdin.close()
        child.wait(timeout=5)


def conflicting_open(fd, path):
    fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)
    try:
        code = ('import errno,os,sys\n'
                'try: os.open(sys.argv[1],os.O_RDONLY|os.O_NONBLOCK)\n'
                'except OSError as e: print(e.errno); sys.exit(0)\n'
                'sys.exit(1)')
        assert checked_child(code, path) == str(errno.EAGAIN)
        notification = signal.sigtimedwait({signal.SIGIO}, 3)
        assert notification is not None and notification.si_signo == signal.SIGIO
        assert fcntl.fcntl(fd, fcntl.F_GETLEASE) != fcntl.F_WRLCK
    finally:
        fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_UNLCK)


def replacement(fd, path):
    staged = path.with_name('replacement')
    staged.write_text('replacement')
    staged.chmod(0o600)
    code = ('import errno,os,sys\n'
            'try: os.replace(sys.argv[1]+"/replacement",sys.argv[1]+"/config.php")\n'
            'except OSError as e: print(e.errno); sys.exit(0)\n'
            'sys.exit(1)')
    assert checked_child(code, path.parent) in (str(errno.EACCES), str(errno.EPERM))
    fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)
    assert path.stat().st_ino == os.fstat(fd).st_ino
    renamed_with_lease = False
    held = True
    child = subprocess.Popen(command('import os,sys; os.replace(sys.argv[1]+"/replacement",sys.argv[1]+"/config.php")',
                                     path.parent, user=False), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        try:
            child.communicate(timeout=2)
            assert child.returncode == 0
            renamed_with_lease = fcntl.fcntl(fd, fcntl.F_GETLEASE) == fcntl.F_WRLCK
        except subprocess.TimeoutExpired:
            fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_UNLCK)
            held = False
            child.communicate(timeout=5)
            assert child.returncode == 0
        code = ('import os,sys\n'
                'try: os.open(sys.argv[1],os.O_RDONLY|os.O_NONBLOCK)\n'
                'except PermissionError: sys.exit(0)\n'
                'sys.exit(1)')
        assert checked_child(code, path) == ''
        assert path.stat().st_ino != os.fstat(fd).st_ino
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
        if held:
            fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_UNLCK)
    return renamed_with_lease


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    old_mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGIO})
    try:
        if signal.SIGIO in signal.sigpending():
            raise RuntimeError('unexpected pending SIGIO')
        with tempfile.TemporaryDirectory(prefix='t4panel-lease-') as name:
            root = Path(name)
            root.chmod(0o755)
            path = root / 'config.php'
            path.write_text('synthetic')
            user = pwd.getpwnam('nobody')
            os.chown(path, user.pw_uid, user.pw_gid)
            path.chmod(0o600)
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                existing_reader(fd, path)
                conflicting_open(fd, path)
                immediate = replacement(fd, path)
            finally:
                os.close(fd)
            acl.exercise(root)
            exchange.exercise(root)
            pending = exchange.pending_exchange(root)
        print(json.dumps({'existingReaderRejected': True, 'conflictingOpenDetected': True,
                          'unprivilegedRenameDenied': True, 'replacementPrivate': True,
                          'replacementWhileLeased': immediate, 'directoryAclRecovered': True,
                          'exchangedOriginalRecovered': True, 'pendingWriterOutcome': pending},
                         separators=(',', ':')))
    finally:
        while signal.sigtimedwait({signal.SIGIO}, 0) is not None:
            pass
        signal.pthread_sigmask(signal.SIG_SETMASK, old_mask)


if __name__ == '__main__':
    main()
