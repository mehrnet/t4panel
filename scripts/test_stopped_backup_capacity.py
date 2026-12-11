#!/usr/bin/env python3
"""Exercise bounded disk usage without filling a filesystem."""
from unittest.mock import patch
import subprocess
import sys

import t4panel_backup_capacity as capacity
import t4panel_backup_sql as sql
import t4panel_stopped_backup as backup
import test_stopped_backup_fixture as fixture

BOT, PEER = fixture.BOT, fixture.PEER


def rejected(callback):
    try:
        callback()
    except (ValueError, RuntimeError, OSError) as error:
        return error
    raise AssertionError('unsafe backup capacity was accepted')


def take(manager, root, key, guard, binding, operation):
    return backup.capture_running(manager, BOT, root / 'worktrees', lambda: binding, key,
        root / 'private' / (BOT + '-' + operation), operation, guard=guard,
        fences=root / 'fences', inbox_root=root / 'inbox', recovery_root=root / 'backup-journal', timeout=1)


def check_running(manager, root, operation):
    assert manager.state(BOT)['state'] == 'running' and manager.readiness.enabled(PEER)
    assert not (root / 'private' / (BOT + '-' + operation)).exists()
    assert not list((root / 'backup-journal').iterdir())


def exercise(manager, root, key, guard, binding):
    operation = 'a' * 32
    with patch.object(capacity, 'RESERVE', 1 << 100):
        error = rejected(lambda: take(manager, root, key, guard, binding, operation))
    assert 'insufficient free disk space' in str(error)
    check_running(manager, root, operation)
    with capacity.slot(root / 'private'):
        error = rejected(lambda: take(manager, root, key, guard, binding, operation))
    assert isinstance(error, BlockingIOError)
    check_running(manager, root, operation)
    cases = (('SQL_LIMIT', 'b', 'database snapshot command failed'),
             ('ARCHIVE_LIMIT', 'c', 'backup archive exceeds size limit'),
             ('INBOX_LIMIT', 'd', 'update inbox exceeds snapshot size limit'))
    for field, digit, message in cases:
        operation = digit * 32
        with patch.object(capacity, field, 128):
            error = rejected(lambda: take(manager, root, key, guard, binding, operation))
        assert message in str(error), str(error)
        check_running(manager, root, operation)
    process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
    def no_space():
        raise RuntimeError('synthetic reserve exhausted')
    try:
        error = rejected(lambda: sql.wait_for_dump(process, 10, no_space))
        assert 'synthetic reserve exhausted' in str(error) and process.poll() is not None
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
