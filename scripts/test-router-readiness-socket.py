#!/usr/bin/env python3
"""Check readiness against the owner and mode emitted by the FPM pool."""
import grp
import importlib.util
import os
from pathlib import Path
import pwd
import socket
import tempfile
from types import SimpleNamespace

BOT = '8863203143'
SPEC = importlib.util.spec_from_file_location('readiness', Path(__file__).with_name('public-router-readiness.py'))
READINESS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(READINESS)


def rejected(callback):
    try:
        callback()
    except (ValueError, OSError):
        return
    raise AssertionError('unsafe FPM socket was accepted')


def run():
    if os.geteuid() != 0:
        raise RuntimeError('this disposable ownership fixture requires root')
    account, group = pwd.getpwnam('www-data'), grp.getgrnam('www-data')
    READINESS.pwd = SimpleNamespace(getpwnam=lambda _name: account)
    READINESS.grp = SimpleNamespace(getgrnam=lambda _name: group)
    with tempfile.TemporaryDirectory(prefix='t4panel-router-socket-') as name:
        root = Path(name)
        trees, runs = root / 'trees', root / 'runs'
        (trees / BOT).mkdir(parents=True, mode=0o755)
        runtime = runs / ('t4panel-' + BOT)
        runtime.mkdir(parents=True, mode=0o750)
        os.chown(runtime, 0, group.gr_gid)
        config = {'worktreeRoot': str(trees), 'runRoot': str(runs)}
        endpoint = runtime / 'web.sock'
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(endpoint))
            listener.listen(5)
            rejected(lambda: READINESS.verify_runtime(config, BOT))
            os.chown(endpoint, account.pw_uid, group.gr_gid)
            os.chmod(endpoint, 0o660)
            READINESS.verify_runtime(config, BOT)
            os.chmod(endpoint, 0o666)
            rejected(lambda: READINESS.verify_runtime(config, BOT))
            os.chmod(endpoint, 0o660)
            os.chmod(runtime, 0o770)
            rejected(lambda: READINESS.verify_runtime(config, BOT))
    print('readiness accepts the provisioned router-owned socket and rejects unsafe ownership or mode')


if __name__ == '__main__':
    run()
