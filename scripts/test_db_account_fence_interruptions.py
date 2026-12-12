#!/usr/bin/env python3
"""Rehearse interrupted database account fences against isolated MariaDB."""
import json
import os
from pathlib import Path
import signal
import time
from unittest.mock import patch

import t4panel_database_credential_sql as sql
import t4panel_db_account_fence as fence
import t4panel_db_account_fence_journal as journal
from db_account_fence_test_support import BOT, PEER, confirm, generated, reject

def interruption(root, socket):
    accounts = generated(PEER)
    state = root / 'interrupted'; state.mkdir(mode=0o700)
    original = fence.mutation.run
    hit = []
    def interrupt(target, bot, operation, user, action, *, panel=None, runtime=None):
        if action == 'kill' and user == accounts[1]['username'] and not hit:
            hit.append(True)
            raise RuntimeError('injected lost response')
        return original(target, bot, operation, user, action, panel=panel, runtime=runtime)
    action = lambda: fence.fence(PEER, 'c' * 32, socket, 'bot_b', accounts, state, confirm=confirm)
    with patch.object(fence.mutation, 'run', side_effect=interrupt):
        reject(action, (RuntimeError,))
    record = json.loads((state / (PEER + '.json')).read_text())
    assert record['stage'] == 'prepared' and all(fence.account_state(socket, item['username']) for item in accounts)
    reject(lambda: fence.verify(PEER, 'c' * 32, socket, 'bot_b', accounts, state, confirm=confirm), (RuntimeError,))
    killed_administrator(socket, action)
    assert action()['accountsFenced'] == 2
    assert fence.verify(PEER, 'c' * 32, socket, 'bot_b', accounts, state, confirm=confirm)['accountsFenced'] == 2
    assert json.loads((state / (PEER + '.json')).read_text())['stage'] == 'fenced'
    descriptor = journal.open_root(state)
    try:
        locked = journal.lock(descriptor, PEER)
        try:
            reject(action, (BlockingIOError,))
        finally:
            os.close(locked)
    finally:
        os.close(descriptor)


def killed_owner(root, socket):
    accounts = generated(BOT, 'b')
    sql.command(socket, 'CREATE DATABASE bot_c')
    for row in accounts:
        sql.create(socket, 'bot_c', row['username'], row['password'])
    state = root / 'killed'; state.mkdir(mode=0o700)
    action = lambda: fence.fence(BOT, 'd' * 32, socket, 'bot_c', accounts, state, confirm=confirm)
    pid = os.fork()
    if pid == 0:
        original = fence.mutation.run
        def terminate(target, bot, operation, user, phase, *, panel=None, runtime=None):
            if phase == 'kill' and user == accounts[1]['username']:
                os._exit(73)
            return original(target, bot, operation, user, phase, panel=panel, runtime=runtime)
        fence.mutation.run = terminate
        try:
            action()
        finally:
            os._exit(74)
    _pid, status = os.waitpid(pid, 0)
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 73
    path = state / (BOT + '.json')
    assert json.loads(path.read_text())['stage'] == 'prepared'
    assert all(fence.account_state(socket, item['username']) for item in accounts)
    assert action()['accountsFenced'] == 2
    saved = path.read_bytes()
    value = json.loads(saved); value['server']['pid'] += 1
    path.write_text(json.dumps(value)); path.chmod(0o600)
    reject(action)
    path.write_bytes(saved); path.chmod(0o600)
    assert action()['accountsFenced'] == 2


def killed_administrator(socket, action):
    operation = 'c' * 32
    pid = os.fork()
    if pid == 0:
        try:
            fence.mutation._execute(socket, fence.mutation.marker(PEER, operation) + ' SELECT SLEEP(10);')
        finally:
            os._exit(0)
    try:
        until = time.monotonic() + 10
        while time.monotonic() < until and not fence.mutation.pending(socket, PEER, operation):
            time.sleep(.05)
        assert fence.mutation.pending(socket, PEER, operation) == 1
        children = Path(f'/proc/{pid}/task/{pid}/children').read_text().split()
        assert len(children) == 1
        client = int(children[0])
        reject(action, (RuntimeError,))
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0); pid = None
        until = time.monotonic() + 10
        while time.monotonic() < until:
            try:
                process = Path(f'/proc/{client}/stat').read_text().rsplit(') ', 1)[1].split()[0]
            except FileNotFoundError:
                break
            if process == 'Z':
                break
            time.sleep(.05)
        else:
            raise AssertionError('database client survived its coordinator')
        until = time.monotonic() + 15
        while time.monotonic() < until and fence.mutation.pending(socket, PEER, operation):
            time.sleep(.05)
        assert fence.mutation.pending(socket, PEER, operation) == 0
    finally:
        if pid is not None:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)


