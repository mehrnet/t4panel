#!/usr/bin/env python3
"""Locked, no-follow access to an offline agent write journal."""
import fcntl
import json
import os
from pathlib import Path
import stat
from contextlib import contextmanager

from t4panel_webhook_config import unique_fields
from t4panel_write_transfer_format import MAX_RECORDS, OPERATION, encoded, record

NOFOLLOW = os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
MARKER = b't4panel-write-journal-v1\n'
PENDING = '.import-pending'


def metadata(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


@contextmanager
def scan(directory):
    descriptor = os.open('.', os.O_RDONLY | os.O_DIRECTORY | NOFOLLOW, dir_fd=directory)
    try:
        with os.scandir(descriptor) as entries:
            yield entries
    finally:
        os.close(descriptor)


def read_file(directory, name, owner, device, limit, *, links=(1,)):
    fd = os.open(name, os.O_RDONLY | NOFOLLOW, dir_fd=directory)
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != owner or before.st_dev != device
                or before.st_nlink not in links or stat.S_IMODE(before.st_mode) != 0o600
                or not 0 < before.st_size <= limit):
            raise ValueError('unsafe journal file')
        with os.fdopen(fd, 'rb', closefd=False) as handle:
            data = handle.read(limit + 1)
        after = os.fstat(fd)
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if len(data) != before.st_size or metadata(after) != metadata(before) or metadata(current) != metadata(before):
            raise ValueError('journal file changed while reading')
        return data
    finally:
        os.close(fd)


class Journal:
    def __init__(self, path, owner):
        self.path, self.owner = Path(path), owner
        self.directory = self.lock = None

    def acquire_lock(self):
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def __enter__(self):
        if (not self.path.is_absolute() or os.path.realpath(self.path) != str(self.path)
                or type(self.owner) is not int or self.owner < 0):
            raise ValueError('invalid journal directory')
        self.directory = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | NOFOLLOW)
        try:
            info = os.fstat(self.directory)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != self.owner or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError('unsafe journal directory')
            self.device = info.st_dev
            self.lock = os.open('.agent.lock', os.O_RDWR | NOFOLLOW, dir_fd=self.directory)
            lock = os.fstat(self.lock)
            if (not stat.S_ISREG(lock.st_mode) or lock.st_uid != self.owner or lock.st_dev != self.device
                    or lock.st_nlink != 1 or stat.S_IMODE(lock.st_mode) != 0o600):
                raise ValueError('unsafe journal lock')
            self.acquire_lock()
            current = os.stat('.agent.lock', dir_fd=self.directory, follow_symlinks=False)
            if (current.st_dev, current.st_ino) != (lock.st_dev, lock.st_ino):
                raise ValueError('journal lock changed')
            if read_file(self.directory, '.initialized', self.owner, self.device, 128) != MARKER:
                raise ValueError('invalid journal marker')
            self.check_root()
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_args):
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None
        if self.directory is not None:
            os.close(self.directory)
            self.directory = None

    def check_root(self):
        opened = os.fstat(self.directory)
        current = os.lstat(self.path)
        if (not stat.S_ISDIR(current.st_mode) or current.st_uid != self.owner
                or stat.S_IMODE(current.st_mode) != 0o700
                or (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino)):
            raise ValueError('journal directory changed')
        lock, named = os.fstat(self.lock), os.stat('.agent.lock', dir_fd=self.directory, follow_symlinks=False)
        if (not stat.S_ISREG(named.st_mode) or named.st_uid != self.owner or named.st_nlink != 1
                or stat.S_IMODE(named.st_mode) != 0o600
                or (named.st_dev, named.st_ino) != (lock.st_dev, lock.st_ino)):
            raise ValueError('journal lock changed')

    def pending(self, bot=None, operation=None, expected=None):
        try:
            data = read_file(self.directory, PENDING, 0, self.device, 4096, links=(1, 2))
        except FileNotFoundError:
            return None
        if expected is not None and data != expected:
            raise RuntimeError('a different journal import is incomplete')
        info = os.stat(PENDING, dir_fd=self.directory, follow_symlinks=False)
        if info.st_nlink == 2 and operation is not None:
            stage = f'.import-marker-{bot}-{operation}.tmp'
            other = os.stat(stage, dir_fd=self.directory, follow_symlinks=False)
            if (other.st_dev, other.st_ino) != (info.st_dev, info.st_ino):
                raise ValueError('invalid linked import marker')
            os.unlink(stage, dir_fd=self.directory)
            os.fsync(self.directory)
        return data

    def prepare_marker(self, bot, operation, data, fault):
        stage = f'.import-marker-{bot}-{operation}.tmp'
        try:
            existing = os.stat(stage, dir_fd=self.directory, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            if (not stat.S_ISREG(existing.st_mode) or existing.st_uid != 0
                    or existing.st_dev != self.device or existing.st_nlink != 1):
                raise ValueError('unsafe staged import marker')
            os.unlink(stage, dir_fd=self.directory)
            os.fsync(self.directory)
        with scan(self.directory) as entries:
            if any(entry.name.startswith('.import-') for entry in entries):
                raise RuntimeError('unclaimed journal import temporary file')
        self.create(stage, data, 0)
        fault('marker_staged')
        os.link(stage, PENDING, src_dir_fd=self.directory, dst_dir_fd=self.directory, follow_symlinks=False)
        fault('marker_linked')
        os.unlink(stage, dir_fd=self.directory)
        os.fsync(self.directory)
        fault('marker_sealed')

    def records(self, bot):
        self.check_root()
        before = os.fstat(self.directory)
        prefix = bot + '.'
        names = []
        with scan(self.directory) as entries:
            for entry in entries:
                name = entry.name
                if name.startswith('.' + prefix) and name.endswith('.tmp'):
                    raise ValueError('unfinished journal record update')
                if name.startswith(prefix) and name.endswith('.json'):
                    operation = name[len(prefix):-5]
                    if not OPERATION.fullmatch(operation):
                        raise ValueError('invalid journal record filename')
                    names.append(name)
                    if len(names) > MAX_RECORDS:
                        raise ValueError('journal exceeds per-bot limit')
        values = []
        for name in sorted(names):
            data = read_file(self.directory, name, self.owner, self.device, 4096)
            item = record(json.loads(data, object_pairs_hook=unique_fields), bot)
            if name != f"{bot}.{item['operationId']}.json":
                raise ValueError('journal record filename does not match')
            values.append(item)
        after = os.fstat(self.directory)
        self.check_root()
        if (before.st_mtime_ns, before.st_ctime_ns) != (after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError('journal changed during snapshot')
        return values

    def create(self, name, data, owner):
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW, 0o600, dir_fd=self.directory)
        try:
            os.fchmod(fd, 0o600)
            os.fchown(fd, owner, -1)
            with os.fdopen(fd, 'wb', closefd=False) as handle:
                if handle.write(data) != len(data):
                    raise OSError('incomplete journal write')
                handle.flush()
            os.fsync(fd)
        finally:
            os.close(fd)

    def publish(self, bot, operation, item, fault):
        target = f"{bot}.{item['operationId']}.json"
        temporary = f".import-{bot}-{operation}-{item['operationId']}.tmp"
        self.create(temporary, encoded(item), self.owner)
        fault('record_staged')
        os.link(temporary, target, src_dir_fd=self.directory, dst_dir_fd=self.directory, follow_symlinks=False)
        fault('record_linked')
        os.unlink(temporary, dir_fd=self.directory)
        os.fsync(self.directory)
        fault('record_sealed')

    def clean_temps(self, bot, operation):
        prefix = f'.import-{bot}-{operation}-'
        names = []
        with scan(self.directory) as entries:
            for entry in entries:
                name = entry.name
                if name == PENDING:
                    continue
                if not name.startswith('.import-'):
                    continue
                if not name.startswith(prefix) or not name.endswith('.tmp'):
                    raise RuntimeError('unclaimed journal import temporary file')
                item = name[len(prefix):-4]
                if not OPERATION.fullmatch(item):
                    raise ValueError('invalid import temporary file')
                names.append(name)
                if len(names) > MAX_RECORDS:
                    raise ValueError('too many import temporary files')
        for name in names:
            info = os.stat(name, dir_fd=self.directory, follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_dev != self.device
                    or info.st_uid not in (0, self.owner) or info.st_nlink not in (1, 2)):
                raise ValueError('unsafe import temporary file')
            os.unlink(name, dir_fd=self.directory)
        os.fsync(self.directory)
