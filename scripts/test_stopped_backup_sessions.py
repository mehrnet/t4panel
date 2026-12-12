#!/usr/bin/env python3
"""Session-state assertions for a journal-aware stopped-backup rehearsal."""
import os
from unittest.mock import patch

import t4panel_session_backup_format as wire
import t4panel_stopped_backup as backup
import t4panel_stopped_backup_set as stopped


def blocked(base, bot, tracked):
    code, body = tracked.worktrees.call(base, 'POST', '/v1/session/revoke', tracked.grant(bot))
    tracked.worktrees.expect(code, 503, body)


def verify(destination, bot, operation, key, zone, reject):
    report = stopped.verify(destination, bot, operation, key)
    assert report['writeJournalIncluded'] and report['sessionStateIncluded']
    path = destination / 'session.json'
    data = path.read_bytes()
    observed = wire.verify(data, bot, zone, operation, stopped.session_key(key))
    assert observed['cutoff'] == 0 and observed['latestIssued'] > 0
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    try:
        reject(lambda: stopped.verify(destination, bot, operation, key))
    finally:
        path.write_bytes(data)
    reject(lambda: wire.verify(data, bot, 'other-zone', operation, stopped.session_key(key)))
    assert stopped.verify(destination, bot, operation, key)['sessionStateIncluded']


def changed(manager, root, key, guard, binding, bot, take, reject):
    path = root / 'sessions' / (bot + '.cutoff')
    original, copy = path.read_bytes(), backup._copy
    def mutate(*args, **kwargs):
        copy(*args, **kwargs)
        cutoff, latest = map(int, original.split())
        path.write_text(f'{cutoff + 1} {latest}\n')
    try:
        with patch.object(backup, '_copy', side_effect=mutate):
            reject(lambda: take(manager, root, key, guard, binding, '4' * 32))
    finally:
        path.write_bytes(original)
    assert manager.state(bot)['state'] == 'running'
    assert not (root / 'private' / (bot + '-' + '4' * 32)).exists()


def missing_seal(root, bot, guard, reject):
    seal = root / 'seals' / (bot + '.seal')
    moved = root / 'seals' / (bot + '.previous')
    seal.rename(moved)
    try:
        def observe():
            with guard.session.observe():
                pass
        reject(observe)
    finally:
        moved.rename(seal)


def replaced_lock(manager, root, key, guard, binding, bot, take, reject):
    lock, previous = root / 'sessions' / (bot + '.lock'), root / 'sessions' / (bot + '.previous')
    copy = backup._copy
    def replace(*args, **kwargs):
        copy(*args, **kwargs)
        info = lock.stat()
        lock.rename(previous)
        lock.touch(mode=0o600)
        os.chown(lock, info.st_uid, info.st_gid)
    try:
        with patch.object(backup, '_copy', side_effect=replace):
            reject(lambda: take(manager, root, key, guard, binding, '5' * 32))
    finally:
        if previous.exists():
            lock.unlink(missing_ok=True)
            previous.rename(lock)
    assert manager.state(bot)['state'] == 'running'
    assert not (root / 'private' / (bot + '-' + '5' * 32)).exists()
