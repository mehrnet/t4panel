#!/usr/bin/env python3
"""Persist and cautiously recover one interrupted test-bot backup."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat

from t4panel_backup_restore import publish_new
from t4panel_lifecycle import checked_bot
from t4panel_scheduler_control import control_lock
from t4panel_stopped_backup_set import OPERATION
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_webhook_config import unique_fields

PHASES = {'preparing', 'stopped', 'resuming'}
FIELDS = {'schema', 'botId', 'operationId', 'phase', 'stoppedState'}


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')


def state_stamp(manager, bot):
    path = manager._state_path(bot)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or info.st_mode & 0o022 or not 0 < info.st_size <= 4096):
            raise ValueError('unsafe lifecycle state for backup recovery')
        content = os.read(fd, 4097)
        after, current = os.fstat(fd), path.lstat()
        stamp = lambda value: (value.st_dev, value.st_ino, value.st_ctime_ns, value.st_size)
        if len(content) != info.st_size or stamp(info) != stamp(after) or stamp(info) != stamp(current):
            raise ValueError('lifecycle state changed while recording backup recovery')
        return {'device': info.st_dev, 'inode': info.st_ino, 'changedNs': info.st_ctime_ns,
                'size': info.st_size, 'sha256': hashlib.sha256(content).hexdigest()}
    finally:
        os.close(fd)


def valid(value, bot, operation):
    if (not isinstance(value, dict) or set(value) != FIELDS or type(value['schema']) is not int
            or value['schema'] != 1 or value['botId'] != bot or value['operationId'] != operation
            or not isinstance(value['phase'], str) or value['phase'] not in PHASES):
        raise ValueError('invalid backup recovery record')
    stamp = value['stoppedState']
    if stamp is None:
        if value['phase'] == 'stopped':
            raise ValueError('backup recovery record lacks stopped state')
    elif (not isinstance(stamp, dict) or set(stamp) != {'device', 'inode', 'changedNs', 'size', 'sha256'}
          or any(type(stamp[key]) is not int or stamp[key] < 0 for key in ('device', 'inode', 'changedNs', 'size'))
          or stamp['inode'] == 0 or not 0 < stamp['size'] <= 4096
          or not isinstance(stamp['sha256'], str) or len(stamp['sha256']) != 64
          or any(ch not in '0123456789abcdef' for ch in stamp['sha256'])):
        raise ValueError('invalid backup recovery state identity')
    return value


class Journal:
    def __init__(self, root, bot, operation):
        checked_bot(bot)
        if not isinstance(operation, str) or not OPERATION.fullmatch(operation):
            raise ValueError('invalid backup recovery operation')
        self.root, self.bot, self.operation = private_root(Path(root), 0), bot, operation
        self.path = self.root / (bot + '.json')

    def read(self):
        fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or not 0 < info.st_size <= 4096):
                raise ValueError('unsafe backup recovery record')
            content = os.read(fd, 4097)
            after, current = os.fstat(fd), self.path.lstat()
            if (len(content) != info.st_size or info.st_ctime_ns != after.st_ctime_ns
                    or (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino)):
                raise ValueError('backup recovery record changed')
        finally:
            os.close(fd)
        value = valid(json.loads(content, object_pairs_hook=unique_fields), self.bot, self.operation)
        if encoded(value) != content:
            raise ValueError('noncanonical backup recovery record')
        return value

    def write(self, phase, stopped, *, create=False):
        value = valid({'schema': 1, 'botId': self.bot, 'operationId': self.operation,
                       'phase': phase, 'stoppedState': stopped}, self.bot, self.operation)
        if create:
            if phase != 'preparing' or stopped is not None:
                raise ValueError('invalid initial backup recovery phase')
        else:
            current = self.read()
            allowed = {'preparing': {'stopped', 'resuming'}, 'stopped': {'resuming'}, 'resuming': {'resuming'}}
            if phase not in allowed[current['phase']] or (current['stoppedState'] is not None
                                                          and current['stoppedState'] != stopped):
                raise ValueError('invalid backup recovery transition')
        temporary = self.root / ('.' + self.bot + '-' + secrets.token_hex(16))
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            with os.fdopen(fd, 'wb', closefd=False) as target:
                target.write(encoded(value))
                target.flush()
                os.fsync(fd)
            if create:
                publish_new(temporary, self.path)
            else:
                os.replace(temporary, self.path)
            directory = os.open(self.root, DIR)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            os.close(fd)
            temporary.unlink(missing_ok=True)

    def finish(self):
        self.read()
        os.unlink(self.path)
        directory = os.open(self.root, DIR)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def is_running(state):
    return state['state'] == 'running' and not state['draining'] and state['publicRoute'] == 'enabled'


def recover(manager, bot, operation, root, *, timeout=30):
    """Resume only if the protected record and stopped state still match."""
    checked_bot(bot)
    if os.geteuid() != 0 or manager.root_uid != 0 or type(timeout) not in (int, float) or not 0 <= timeout <= 300:
        raise ValueError('invalid backup recovery request')
    journal = Journal(root, bot, operation)
    with control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        operation_fd = manager._operation_lock(bot, blocking=False)
        try:
            record = journal.read()
            state = manager.state(bot)
            if is_running(state):
                journal.finish()
                return {'botId': bot, 'operationId': operation, 'outcome': 'already_running'}
            if (record['phase'] not in ('stopped', 'resuming') or record['stoppedState'] is None
                    or state['state'] != 'stopped' or not state['draining'] or state['publicRoute'] != 'disabled'
                    or state_stamp(manager, bot) != record['stoppedState']):
                raise RuntimeError('backup recovery is ambiguous; inspect the bot before resuming')
            manager._check_webhook_transition(bot)
            manager._check_fpm_transaction(bot)
            journal.write('resuming', record['stoppedState'])
            manager._start_locked(bot, timeout)
            if not is_running(manager.state(bot)):
                raise RuntimeError('backup recovery could not confirm the running bot')
            journal.finish()
            return {'botId': bot, 'operationId': operation, 'outcome': 'resumed'}
        finally:
            os.close(operation_fd)


def resume(manager, bot, timeout, journal, stopped):
    """Keep the bot available even if recording the resume phase fails."""
    journal_error = None
    try:
        journal.write('resuming', stopped)
    except Exception as error:
        journal_error = error
    manager._check_webhook_transition(bot)
    manager._start_locked(bot, timeout)
    if not is_running(manager.state(bot)):
        raise RuntimeError('backup could not confirm the resumed bot')
    if journal_error is not None:
        raise RuntimeError('backup journal update failed; bot resumed, inspect its journal') from journal_error
    journal.finish()
