#!/usr/bin/env python3
"""Exercise bounded disk usage without filling a filesystem."""
from unittest.mock import patch

import t4panel_backup_capacity as capacity
import t4panel_stopped_backup as backup
import test_stopped_backup_fixture as fixture

BOT, PEER = fixture.BOT, fixture.PEER


def rejected(callback):
    try:
        callback()
    except (ValueError, RuntimeError, OSError):
        return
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
        rejected(lambda: take(manager, root, key, guard, binding, operation))
    check_running(manager, root, operation)
    with capacity.slot(root / 'private'):
        rejected(lambda: take(manager, root, key, guard, binding, operation))
    check_running(manager, root, operation)
    for field, digit in (('SQL_LIMIT', 'b'), ('ARCHIVE_LIMIT', 'c'), ('INBOX_LIMIT', 'd')):
        operation = digit * 32
        with patch.object(capacity, field, 128):
            rejected(lambda: take(manager, root, key, guard, binding, operation))
        check_running(manager, root, operation)
