#!/usr/bin/env python3
"""Run fixed Git reads under a bot identity with bounded time and output."""
import os
import selectors
import signal
import subprocess
import time

from t4panel_git_sandbox import ProcessFilter

MAX_OUTPUT = 128 * 1024
TIMEOUT = 8
ENV = {'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent', 'XDG_CONFIG_HOME': '/nonexistent',
       'LC_ALL': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null',
       'GIT_TERMINAL_PROMPT': '0', 'GIT_OPTIONAL_LOCKS': '0', 'GIT_NO_REPLACE_OBJECTS': '1',
       'GIT_NO_LAZY_FETCH': '1', 'GIT_ATTR_NOSYSTEM': '1'}


def _read(process, timeout=TIMEOUT, *, fail_stderr=False):
    deadline = time.monotonic() + timeout
    result = bytearray()
    selector = selectors.DefaultSelector()
    try:
        selector.register(process.stdout, selectors.EVENT_READ)
        if fail_stderr:
            selector.register(process.stderr, selectors.EVENT_READ)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            ready = selector.select(remaining) if remaining > 0 else []
            if not ready:
                raise TimeoutError('Git history timed out')
            for selected, _events in ready:
                chunk = os.read(selected.fd, min(16384, MAX_OUTPUT + 1 - len(result)))
                if not chunk:
                    selector.unregister(selected.fileobj)
                elif selected.fileobj is process.stderr:
                    raise ValueError('Git status reported a warning')
                else:
                    result.extend(chunk)
                    if len(result) > MAX_OUTPUT:
                        raise ValueError('Git history exceeds its response limit')
        status = process.wait(timeout=max(0.01, deadline - time.monotonic()))
        return status, bytes(result)
    finally:
        selector.close()


def run(git, account, arguments, *, tree=None, no_children=False):
    command = ['/usr/bin/git', '--no-pager', '-c', 'safe.directory=*', '-c', 'core.hooksPath=/dev/null',
               '-c', 'core.fsmonitor=false', '-c', 'log.showSignature=false',
               f'--git-dir=/proc/self/fd/{git}']
    if tree is not None:
        command.append(f'--work-tree=/proc/self/fd/{tree}')
    if no_children:
        command.extend(['-c', 'core.preloadIndex=false', '-c', 'index.threads=1'])
    command.extend(arguments)
    descriptors = (git,) if tree is None else (git, tree)
    sandbox = ProcessFilter() if no_children else None
    try:
        process = subprocess.Popen(command, cwd='/', env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE if no_children else subprocess.DEVNULL,
                                   pass_fds=descriptors, user=account.pw_uid, group=account.pw_gid,
                                   extra_groups=(), start_new_session=True,
                                   preexec_fn=sandbox.apply if sandbox else None)
    finally:
        if sandbox:
            sandbox.close()
    try:
        return _read(process, fail_stderr=no_children)
    finally:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        process.stdout.close()
        if process.stderr:
            process.stderr.close()
