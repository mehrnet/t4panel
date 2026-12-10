#!/usr/bin/env python3
"""Prepare protected PHP CLI inheritance for one selected PHP version."""
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat


def directory(path):
    mask = os.umask(0o022)
    try:
        try:
            path.mkdir(mode=0o755)
        except FileExistsError:
            pass
    finally:
        os.umask(mask)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
            or stat.S_IMODE(info.st_mode) != 0o755 or os.path.realpath(path) != str(path)):
        raise ValueError('unsafe scheduler PHP CLI directory')


def symlink(path, target):
    try:
        os.symlink(target, path)
    except FileExistsError:
        pass
    info = path.lstat()
    if not stat.S_ISLNK(info.st_mode) or info.st_uid != 0 or os.readlink(path) != target:
        raise ValueError('unsafe scheduler PHP CLI executable alias')


def recover_temporary_files(version_dir, destination):
    """Remove only interrupted, root-owned files from this locked version."""
    try:
        published = destination.lstat()
    except FileNotFoundError:
        published = None
    with os.scandir(version_dir) as entries:
        for index, entry in enumerate(entries):
            if index >= 1024:
                raise ValueError('too many scheduler PHP CLI preparation files')
            if not re.fullmatch(r'\.cli-ini-[0-9a-f]{32}', entry.name):
                continue
            info = entry.stat(follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                    or stat.S_IMODE(info.st_mode) not in (0o600, 0o644) or info.st_size > 4096):
                continue
            legacy_link = (published is not None and info.st_nlink == 2
                           and (info.st_dev, info.st_ino) == (published.st_dev, published.st_ino))
            if info.st_nlink == 1 or legacy_link:
                os.unlink(entry.path)


def ini_file(path, bootstrap):
    contents = f'auto_prepend_file = "{bootstrap}"\n'.encode('ascii')
    if not os.path.lexists(path):
        temporary = path.parent.parent / ('.cli-ini-' + secrets.token_hex(16))
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            os.fchmod(descriptor, 0o644)
            if os.write(descriptor, contents) != len(contents):
                raise OSError('incomplete scheduler PHP CLI configuration')
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        try:
            # The protected directory and per-version lock exclude cooperating writers.
            os.rename(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o644 or os.read(descriptor, len(contents) + 1) != contents):
            raise ValueError('unsafe scheduler PHP CLI configuration')
    finally:
        os.close(descriptor)


def prepare(version, php, bootstrap, *, root=Path('/run/lock')):
    """Return a version-pinned PATH entry and inherited bootstrap scan directory."""
    if (os.geteuid() != 0 or not isinstance(version, str) or not re.fullmatch(r'[0-9]+\.[0-9]+', version)
            or not isinstance(php, str) or not re.fullmatch(r'/[A-Za-z0-9_./-]+', php)
            or '..' in Path(php).parts or '..' in Path(bootstrap).parts
            or not re.fullmatch(r'/[A-Za-z0-9_./-]+', str(bootstrap))):
        raise ValueError('invalid scheduler PHP CLI settings')
    root = Path(root)
    info = root.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or os.path.realpath(root) != str(root)
            or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
        raise ValueError('unsafe scheduler PHP CLI parent')
    parent = root / 't4panel-php-cli'
    directory(parent)
    version_dir = parent / version
    directory(version_dir)
    descriptor = os.open(version_dir / 'prepare.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError('unsafe scheduler PHP CLI lock')
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        bin_dir, scan_dir = version_dir / 'bin', version_dir / 'conf.d'
        directory(bin_dir)
        directory(scan_dir)
        symlink(bin_dir / 'php', php)
        recover_temporary_files(version_dir, scan_dir / '99-t4panel.ini')
        ini_file(scan_dir / '99-t4panel.ini', str(bootstrap))
        if sorted(os.listdir(bin_dir)) != ['php'] or sorted(os.listdir(scan_dir)) != ['99-t4panel.ini']:
            raise ValueError('unexpected scheduler PHP CLI configuration')
        return str(bin_dir), str(scan_dir)
    finally:
        os.close(descriptor)
