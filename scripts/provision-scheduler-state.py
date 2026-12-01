#!/usr/bin/env python3
"""Initialize an empty shared-scheduler state on a new, offline zone."""
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import sys

CONFIG = Path('/etc/t4panel-scheduler')
STATE = Path('/var/lib/t4panel-scheduler')
RUNTIME = Path('/run/t4panel-scheduler')
SEAL = 'fault-reservations.seal'
JOURNAL = 'fault-reservations.json'
MARKER = 'fault-reservations.initialized'
EMPTY = b'{"schema":1,"bots":[]}\n'
MAX_BYTES = 256 * 1024
BOT_ID = re.compile(r'[1-9][0-9]{0,19}\Z', re.ASCII)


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


def provision(config=CONFIG, state=STATE, runtime=RUNTIME, *, existing=False):
    if os.geteuid() != 0:
        raise PermissionError('scheduler provisioning requires root')
    lock_fd = singleton(runtime)
    try:
        write_initial_state(config, state, existing=existing)
    finally:
        os.close(lock_fd)


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate scheduler journal field')
        result[key] = value
    return result


def read_existing_state(directory, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                 dir_fd=directory)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_BYTES):
            raise ValueError('unsafe existing scheduler state')
        with os.fdopen(fd, 'rb', closefd=False) as source:
            contents = source.read(MAX_BYTES + 1)
        if len(contents) > MAX_BYTES:
            raise ValueError('existing scheduler state exceeds its size limit')
        doc = json.loads(contents, object_pairs_hook=reject_duplicate_keys)
        if (not isinstance(doc, dict) or set(doc) != {'schema', 'bots'}
                or type(doc['schema']) is not int or doc['schema'] != 1
                or not isinstance(doc['bots'], list) or len(doc['bots']) > 2048
                or any(not isinstance(bot, str) or not BOT_ID.fullmatch(bot) for bot in doc['bots'])
                or len(set(doc['bots'])) != len(doc['bots'])):
            raise ValueError('invalid existing scheduler state')
        return doc['bots']
    finally:
        os.close(fd)


def write_initial_state(config, state, *, existing):
    config_fd = open_directory(config, private=False)
    try:
        state_fd = open_directory(state, private=True)
        try:
            try:
                os.stat(SEAL, dir_fd=config_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ValueError('scheduler initialization seal already exists')
            if existing:
                read_existing_state(state_fd, JOURNAL)
                if read_existing_state(state_fd, MARKER):
                    raise ValueError('invalid scheduler initialization marker')
            else:
                if os.listdir(state_fd):
                    raise ValueError('scheduler state directory is not empty')
                create_file(state_fd, JOURNAL)
                create_file(state_fd, MARKER)
            # Publish the seal last; an interrupted first install stays closed.
            create_file(config_fd, SEAL)
        finally:
            os.close(state_fd)
    finally:
        os.close(config_fd)


def main():
    if sys.argv[1:] not in (['--fresh-offline-zone'], ['--seal-existing-offline-zone']):
        print('usage: provision-scheduler-state.py --fresh-offline-zone|--seal-existing-offline-zone',
              file=sys.stderr)
        return 2
    try:
        provision(existing=sys.argv[1] == '--seal-existing-offline-zone')
        return 0
    except (OSError, ValueError, PermissionError) as error:
        print(f'scheduler state provisioning failed: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
