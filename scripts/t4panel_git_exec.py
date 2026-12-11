#!/usr/bin/env python3
"""Run fixed Git reads under a bot identity with bounded time and output."""
import os
import selectors
import signal
import subprocess
import time

MAX_OUTPUT = 128 * 1024
TIMEOUT = 8
ENV = {'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent', 'XDG_CONFIG_HOME': '/nonexistent',
       'LC_ALL': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null',
       'GIT_TERMINAL_PROMPT': '0', 'GIT_OPTIONAL_LOCKS': '0', 'GIT_NO_REPLACE_OBJECTS': '1',
       'GIT_NO_LAZY_FETCH': '1', 'GIT_ATTR_NOSYSTEM': '1'}


def _read(process, timeout=TIMEOUT):
    deadline = time.monotonic() + timeout
    result = bytearray()
    selector = selectors.DefaultSelector()
    try:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError('Git history timed out')
            chunk = os.read(process.stdout.fileno(), min(16384, MAX_OUTPUT + 1 - len(result)))
            if not chunk:
                break
            result.extend(chunk)
            if len(result) > MAX_OUTPUT:
                raise ValueError('Git history exceeds its response limit')
        status = process.wait(timeout=max(0.01, deadline - time.monotonic()))
        return status, bytes(result)
    finally:
        selector.close()


def run(git, account, arguments, *, tree=None):
    command = ['/usr/bin/git', '--no-pager', '-c', 'safe.directory=*', '-c', 'core.hooksPath=/dev/null',
               '-c', 'core.fsmonitor=false', '-c', 'log.showSignature=false',
               f'--git-dir=/proc/self/fd/{git}']
    if tree is not None:
        command.append(f'--work-tree=/proc/self/fd/{tree}')
    command.extend(arguments)
    descriptors = (git,) if tree is None else (git, tree)
    process = subprocess.Popen(command, cwd='/', env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, pass_fds=descriptors, user=account.pw_uid,
                               group=account.pw_gid, extra_groups=(), start_new_session=True)
    try:
        return _read(process)
    finally:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        process.stdout.close()
