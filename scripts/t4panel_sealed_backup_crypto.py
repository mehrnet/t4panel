#!/usr/bin/env python3
"""Invoke system age with native X25519 keys and bounded output."""
import os
from pathlib import Path
import re
import resource
import stat
import subprocess

from t4panel_sealed_backup_frame import MAX_FRAME
from t4panel_backup_transfer_auth import _signature
from t4panel_telegram_install_paths import private_root

AGE = Path('/usr/bin/age')
MAX_CIPHER = MAX_FRAME + 4 * 1024 * 1024
RECIPIENT = re.compile(r'age1[023456789acdefghjklmnpqrstuvwxyz]{58}\Z', re.ASCII)
IDENTITY = re.compile(rb'AGE-SECRET-KEY-1[023456789ACDEFGHJKLMNPQRSTUVWXYZ]{58}\Z', re.ASCII)
ARGUMENT = re.compile(rb'-> X25519 [A-Za-z0-9+/]{43}\n\Z')
BODY = re.compile(rb'[A-Za-z0-9+/]{43}\n\Z')
MAC = re.compile(rb'--- [A-Za-z0-9+/]{43}\n\Z')


def executable():
    info = AGE.stat(follow_symlinks=False)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
            or not info.st_mode & stat.S_IXUSR):
        raise ValueError('unsafe age executable')
    return str(AGE)


def identity(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('invalid age identity path')
    private_root(path.parent, 0)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or not 1 <= info.st_size <= 4096):
            raise ValueError('unsafe age identity')
        content = os.read(fd, 4097)
        lines = [line for line in content.splitlines() if line and not line.startswith(b'#')]
        if len(content) != info.st_size or len(lines) != 1 or not IDENTITY.fullmatch(lines[0]):
            raise ValueError('age identity must contain exactly one native key')
        os.lseek(fd, 0, os.SEEK_SET)
        return fd
    except BaseException:
        os.close(fd)
        raise


def file_limit(limit):
    _soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    if hard != resource.RLIM_INFINITY:
        limit = min(limit, hard)
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))


def native_header(source):
    lines = [source.readline(128) for _ in range(4)]
    if (lines[0] != b'age-encryption.org/v1\n' or not ARGUMENT.fullmatch(lines[1])
            or not BODY.fullmatch(lines[2]) or not MAC.fullmatch(lines[3])):
        raise ValueError('unsupported age recipient header')
    source.seek(0)


def run(source, target, *, recipient=None, identity_fd=None):
    if (recipient is None) == (identity_fd is None):
        raise ValueError('invalid age operation')
    binary = executable()
    if recipient is not None:
        if not isinstance(recipient, str) or not RECIPIENT.fullmatch(recipient):
            raise ValueError('invalid native age recipient')
        args, inherited, limit = [binary, '-r', recipient], (), MAX_CIPHER
    else:
        args = [binary, '-d', '-i', f'/proc/self/fd/{identity_fd}']
        inherited, limit = (identity_fd,), MAX_FRAME
    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    # The descriptor is passed directly to age; buffered reads could leave its
    # kernel offset past the header even after a buffer-local seek.
    with os.fdopen(source_fd, 'rb', buffering=0) as incoming:
        before = os.fstat(source_fd)
        source_limit = MAX_FRAME if recipient is not None else MAX_CIPHER
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or before.st_nlink != 1
                or stat.S_IMODE(before.st_mode) != 0o600 or not 0 < before.st_size <= source_limit):
            raise ValueError('unsafe age input')
        if recipient is None:
            native_header(incoming)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, 'wb') as output:
            subprocess.run(args, stdin=incoming, stdout=output, stderr=subprocess.DEVNULL,
                           env={'PATH': '/usr/bin:/bin'}, pass_fds=inherited, check=True,
                           timeout=600, preexec_fn=lambda: file_limit(limit))
            output.flush()
            os.fsync(output.fileno())
            if not 0 < os.fstat(output.fileno()).st_size <= limit:
                raise ValueError('invalid age output size')
            if _signature(os.fstat(source_fd)) != _signature(before):
                raise ValueError('age input changed during processing')
