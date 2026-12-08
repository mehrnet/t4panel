#!/usr/bin/env python3
"""Pin the local FPM process used by the one static Pizza test pilot."""
import hashlib
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess

from t4panel_live_agent_identity import process_start

BOT = '8863203143'
UNIT = 't4panel-8863203143-php.service'
USER = 't4pilot886320'
RUNTIME = Path('/run/t4panel-8863203143')
BOOTSTRAP = Path('/etc/t4panel-pizza-pilot/bootstrap.php')
BOOTSTRAP_SHA256 = 'b100f55712318c74ecaa17b2e19e7e3d519281e382e7c6881c7239cdc9c6cfb6'


def state():
    args = ['/usr/bin/systemctl', 'show', UNIT, '--property=ActiveState', '--property=MainPID',
            '--property=InvocationID', '--property=User']
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                            timeout=5, check=True, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    fields = {}
    for line in result.stdout.splitlines():
        key, value = line.split('=', 1)
        if key in fields:
            raise RuntimeError('duplicate FPM state')
        fields[key] = value
    if (set(fields) != {'ActiveState', 'MainPID', 'InvocationID', 'User'}
            or fields['ActiveState'] != 'active' or fields['User'] != USER
            or not fields['MainPID'].isdigit() or int(fields['MainPID']) < 2
            or not re.fullmatch(r'[0-9a-f]{32}', fields['InvocationID'])):
        raise RuntimeError('test-bot FPM cannot be verified')
    return int(fields['MainPID']), fields['InvocationID']


def stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def bootstrap():
    descriptor = os.open(BOOTSTRAP, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        before = os.fstat(descriptor)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or before.st_nlink != 1
                or before.st_mode & 0o022 or not 0 < before.st_size <= 1024 * 1024):
            raise RuntimeError('unsafe test-bot bootstrap')
        with os.fdopen(descriptor, 'rb', closefd=False) as source:
            content = source.read(1024 * 1024 + 1)
        if (len(content) != before.st_size or stamp(before) != stamp(os.fstat(descriptor))
                or stamp(before) != stamp(BOOTSTRAP.lstat())
                or hashlib.sha256(content).hexdigest() != BOOTSTRAP_SHA256):
            raise RuntimeError('test-bot bootstrap changed')
    finally:
        os.close(descriptor)


class FpmIdentity:
    def __init__(self):
        if os.geteuid() != 0:
            raise PermissionError('FPM observation requires root')
        self.pid, self.invocation = state()
        self.started = process_start(self.pid)
        identity = pwd.getpwnam(USER)
        self.uid, self.gid = identity.pw_uid, identity.pw_gid
        binary = os.stat(f'/proc/{self.pid}/exe')
        if (not stat.S_ISREG(binary.st_mode) or binary.st_uid != 0 or binary.st_nlink != 1
                or binary.st_mode & 0o022 or not 0 < binary.st_size <= 128 * 1024 * 1024):
            raise RuntimeError('unsafe test-bot FPM executable')
        self.binary = stamp(binary)
        self.verify()

    def verify(self):
        if state() != (self.pid, self.invocation) or process_start(self.pid) != self.started:
            raise RuntimeError('test-bot FPM process changed')
        if os.stat(f'/proc/{self.pid}').st_uid != self.uid:
            raise RuntimeError('test-bot FPM user changed')
        if stamp(os.stat(f'/proc/{self.pid}/exe')) != self.binary:
            raise RuntimeError('test-bot FPM executable changed')
        bootstrap()
        for path in (RUNTIME, RUNTIME / 'web.sock'):
            host = path.lstat()
            process = os.stat(f'/proc/{self.pid}/root' + str(path))
            if (host.st_dev, host.st_ino) != (process.st_dev, process.st_ino):
                raise RuntimeError('test-bot runtime differs from host')
        if state() != (self.pid, self.invocation) or process_start(self.pid) != self.started:
            raise RuntimeError('test-bot FPM process changed')
