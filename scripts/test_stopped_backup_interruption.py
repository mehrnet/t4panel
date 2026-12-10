#!/usr/bin/env python3
"""Exercise crash recovery and stale lifecycle-state rejection in CI."""
import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import select
import shutil
import signal
import sys
import time
from unittest.mock import patch

import t4panel_backup_transaction as transaction
import t4panel_stopped_backup as backup
import test_stopped_backup_fixture as fixture

BOT, PEER = fixture.BOT, fixture.PEER


class DiskReadiness:
    def __init__(self, path):
        self.path = path
        self.path.write_text(json.dumps({BOT: True, PEER: True}))

    def enabled(self, bot):
        return json.loads(self.path.read_text())[bot]

    def set(self, action, bot):
        data = json.loads(self.path.read_text())
        data[bot] = action == 'enable'
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(data))
        os.replace(temporary, self.path)


def rejected(callback):
    try:
        callback()
    except (ValueError, RuntimeError, OSError):
        return
    raise AssertionError('unsafe interrupted backup recovery was accepted')


def kill_during_capture(manager, root, key, guard, binding):
    operation = '6' * 32
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read)
        try:
            def wait_for_kill(*_args, **_kwargs):
                os.write(write, b'ready')
                time.sleep(120)
                raise RuntimeError('fixture was not interrupted')
            with patch.object(backup.backup, 'create', side_effect=wait_for_kill):
                backup.capture_running(manager, BOT, root / 'worktrees', lambda: binding, key,
                    root / 'private' / (BOT + '-' + operation), operation, guard=guard,
                    fences=root / 'fences', inbox_root=root / 'inbox', recovery_root=root / 'backup-journal')
        except BaseException as error:
            os.write(write, ('error: ' + str(error)).encode()[:1024])
        finally:
            os._exit(1)
    os.close(write)
    try:
        if not select.select([read], [], [], 30)[0] or os.read(read, 1024) != b'ready':
            raise AssertionError('interrupted backup did not reach its capture fence')
        state = manager.state(BOT)
        assert state['state'] == 'stopped' and state['draining'] and manager.readiness.enabled(PEER)
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        pid = None
        journal = transaction.Journal(root / 'backup-journal', BOT, operation)
        assert journal.read()['phase'] == 'stopped'
        cli = fixture.load('recover_stopped_backup_cli', 'recover-test-bot-backup.py')
        output, error = StringIO(), StringIO()
        args = ['recover-test-bot-backup', BOT, operation, '--recovery-root', str(root / 'backup-journal'),
                '--drain-timeout', '1']
        with patch.object(cli, 'manager', return_value=manager), patch.object(sys, 'argv', args), \
                redirect_stdout(output), redirect_stderr(error):
            assert cli.main() == 0, error.getvalue()
        result = json.loads(output.getvalue())
        assert result['outcome'] == 'resumed' and manager.state(BOT)['state'] == 'running'
        assert manager.readiness.enabled(PEER) and not journal.path.exists()
        assert not (root / 'private' / (BOT + '-' + operation)).exists()
    finally:
        os.close(read)
        if pid is not None:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        for path in (root / 'private').glob('.stopped-' + BOT + '-' + operation + '-*'):
            shutil.rmtree(path)


def stale_and_ambiguous(manager, root):
    directory = root / 'backup-journal'
    journal = transaction.Journal(directory, BOT, '7' * 32)
    journal.write('preparing', None, create=True)
    rejected(lambda: transaction.recover(manager, BOT, '8' * 32, directory, timeout=1))
    manager.stop(BOT, timeout=0)
    rejected(lambda: transaction.recover(manager, BOT, '7' * 32, directory, timeout=1))
    journal.write('stopped', transaction.state_stamp(manager, BOT))
    manager.stop(BOT, timeout=0)
    rejected(lambda: transaction.recover(manager, BOT, '7' * 32, directory, timeout=1))
    assert manager.state(BOT)['state'] == 'stopped' and manager.readiness.enabled(PEER)
    journal.finish()
    manager.start(BOT, timeout=0)
    journal.write('preparing', None, create=True)
    assert transaction.recover(manager, BOT, '7' * 32, directory, timeout=1)['outcome'] == 'already_running'
    assert not list(directory.iterdir())


def journal_write_failure(manager, root, key, guard, binding):
    operation = '9' * 32
    original = transaction.Journal.write
    def fail_resume(journal, phase, stopped, **kwargs):
        if phase == 'resuming':
            raise OSError('synthetic journal write failure')
        return original(journal, phase, stopped, **kwargs)
    with patch.object(transaction.Journal, 'write', fail_resume), \
            patch.object(backup, '_copy', side_effect=RuntimeError('synthetic capture failure')):
        rejected(lambda: backup.capture_running(manager, BOT, root / 'worktrees', lambda: binding, key,
            root / 'private' / (BOT + '-' + operation), operation, guard=guard,
            fences=root / 'fences', inbox_root=root / 'inbox', recovery_root=root / 'backup-journal'))
    assert manager.state(BOT)['state'] == 'running' and manager.readiness.enabled(PEER)
    assert transaction.Journal(root / 'backup-journal', BOT, operation).read()['phase'] == 'stopped'
    assert transaction.recover(manager, BOT, operation, root / 'backup-journal', timeout=1)['outcome'] == 'already_running'


def exercise(manager, root, key, guard, binding):
    previous = manager.readiness
    manager.readiness = DiskReadiness(root / 'readiness.json')
    try:
        kill_during_capture(manager, root, key, guard, binding)
        stale_and_ambiguous(manager, root)
        journal_write_failure(manager, root, key, guard, binding)
    finally:
        manager.readiness = previous
