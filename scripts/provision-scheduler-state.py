#!/usr/bin/env python3
"""Initialize an empty shared-scheduler state on a new, offline zone."""
import fcntl
import os
from pathlib import Path
import stat
import sys

CONFIG = Path('/etc/t4panel-scheduler')
STATE = Path('/var/lib/t4panel-scheduler')
RUNTIME = Path('/run/t4panel-scheduler')
SEAL = 'fault-reservations.seal'
JOURNAL = 'fault-reservations.json'
MARKER = 'fault-reservations.initialized'
EMPTY = b'{"schema":1,"bots":[]}\n'


def open_directory(path, *, private):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
            or info.st_mode & (0o077 if private else 0o022)
            or os.path.realpath(path) != str(path)):
        raise ValueError(f'unsafe scheduler directory: {path}')
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    actual = os.fstat(fd)
    if (actual.st_dev, actual.st_ino) != (info.st_dev, info.st_ino):
        os.close(fd)
        raise ValueError('scheduler directory changed during provisioning')
    return fd


def create_file(directory, name):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                 0o600, dir_fd=directory)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb', closefd=False) as output:
            output.write(EMPTY)
            output.flush()
            os.fsync(fd)
    finally:
        os.close(fd)
    os.fsync(directory)


def singleton(runtime):
    directory = open_directory(runtime, private=False)
    try:
        fd = os.open('scheduler.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o640, dir_fd=directory)
    finally:
        os.close(directory)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or info.st_mode & 0o022):
            raise ValueError('unsafe scheduler singleton lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except Exception:
        os.close(fd)
        raise


def provision(config=CONFIG, state=STATE, runtime=RUNTIME):
    if os.geteuid() != 0:
        raise PermissionError('scheduler provisioning requires root')
    lock_fd = singleton(runtime)
    try:
        write_initial_state(config, state)
    finally:
        os.close(lock_fd)


def write_initial_state(config, state):
    config_fd = open_directory(config, private=False)
    try:
        state_fd = open_directory(state, private=True)
        try:
            if os.listdir(state_fd):
                raise ValueError('scheduler state directory is not empty')
            try:
                os.stat(SEAL, dir_fd=config_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ValueError('scheduler initialization seal already exists')
            create_file(state_fd, JOURNAL)
            create_file(state_fd, MARKER)
            # Publish the seal last; an interrupted first install stays closed.
            create_file(config_fd, SEAL)
        finally:
            os.close(state_fd)
    finally:
        os.close(config_fd)


def main():
    if sys.argv[1:] != ['--fresh-offline-zone']:
        print('usage: provision-scheduler-state.py --fresh-offline-zone', file=sys.stderr)
        return 2
    try:
        provision()
        return 0
    except (OSError, ValueError, PermissionError) as error:
        print(f'scheduler state provisioning failed: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
