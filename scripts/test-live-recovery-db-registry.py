#!/usr/bin/env python3
"""Rehearse agent-registry-bound recovery with disposable systemd and MariaDB."""
import grp
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shutil
import sys
import tempfile
from threading import Event, Thread
from unittest.mock import patch

from t4panel_access_epoch import set_epoch
from t4panel_recovery_capture import verify_capture
from t4panel_source_fence import prepare
import t4panel_live_agent_identity as agent_identity
import test_recovery_account_fence_support as database_fixture


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


COORD = load('registry_capture_fixture', 'test-live-recovery-coordinated.py')
LIVE, FIXTURE, TRACKED, PAIR = COORD.LIVE, COORD.FIXTURE, COORD.TRACKED, COORD.PAIR
BOT, PEER = COORD.BOT, COORD.PEER


def registry_file(root, socket, accounts):
    parent = root / 'registry'; parent.mkdir(mode=0o755)
    panel = accounts[0]
    value = {'schema': 1, 'bindings': [
        {'botId': BOT, 'socket': str(socket), 'database': 'fence_test',
         'username': panel['username'], 'password': panel['password'], 'writable': True},
        {'botId': PEER, 'socket': str(socket), 'database': 'peer_test',
         'username': 'peer', 'password': 'fixture', 'writable': True},
    ]}
    path = parent / 'databases.json'
    path.write_text(json.dumps(value, separators=(',', ':')))
    os.chown(path, 0, grp.getgrgid(pwd.getpwnam('nobody').pw_gid).gr_gid)
    path.chmod(0o640)
    return path


def changed_binding(manager, root, digest, paths, account_fence):
    path = account_fence['registry']
    saved = path.read_bytes()
    started, release, result = Event(), Event(), []
    original = LIVE.live.capture.backup.create
    def held(*args, **kwargs):
        started.set()
        if not release.wait(30):
            raise TimeoutError('registry fixture was not released')
        return original(*args, **kwargs)
    def capture():
        try:
            result.append(COORD.take(manager, root, digest, paths, 'registry-changed', account_fence=account_fence))
        except Exception as error:
            result.append(error)
    with patch.object(LIVE.live.capture.backup, 'create', side_effect=held):
        thread = Thread(target=capture, daemon=True)
        thread.start()
        try:
            if not started.wait(30):
                if result and isinstance(result[0], Exception):
                    raise result[0]
                raise TimeoutError('registry capture did not start')
            changed = json.loads(saved)
            changed['bindings'][0]['password'] = 'changed'
            path.write_text(json.dumps(changed, separators=(',', ':')))
        finally:
            release.set(); thread.join(timeout=60)
            path.write_bytes(saved); path.chmod(0o640)
    assert not thread.is_alive() and len(result) == 1
    assert isinstance(result[0], ValueError) and str(result[0]) == 'panel database binding changed'
    assert not (paths[3] / 'registry-changed').exists()


def exercise(manager, root, base, digest, paths, account_fence, pid):
    registry = account_fence['registry']
    wrong = registry.with_name('other.json')
    shutil.copyfile(registry, wrong); os.chown(wrong, 0, pwd.getpwnam('nobody').pw_gid); wrong.chmod(0o640)
    candidate = {**account_fence, 'registry': wrong}
    COORD.reject(lambda: COORD.take(manager, root, digest, paths, 'wrong-registry', account_fence=candidate),
                 RuntimeError, 'agent is not configured')
    assert not (account_fence['journalRoot'] / (BOT + '.json')).exists()
    actual_stat = os.stat
    agent_socket = f"/proc/{pid}/root{account_fence['socket']}"
    def different_socket(path, *args, **kwargs):
        value = actual_stat(path, *args, **kwargs)
        if isinstance(path, (str, bytes, Path)) and os.fsdecode(path) == agent_socket:
            fields = list(value); fields[1] += 1
            return os.stat_result(fields)
        return value
    with patch.object(agent_identity.os, 'stat', side_effect=different_socket):
        COORD.reject(lambda: COORD.take(manager, root, digest, paths, 'wrong-socket', account_fence=account_fence),
                     RuntimeError, 'agent directory differs from the host')
    assert not (account_fence['journalRoot'] / (BOT + '.json')).exists()
    result = COORD.run_capture(manager, root, base, digest, paths, 'registry-good', account_fence=account_fence)
    assert result['panelBindingVerified'] and not result['sourceComplete'] and not result['safeToActivate']
    changed_binding(manager, root, digest, paths, account_fence)
    result = COORD.take(manager, root, digest, paths, 'registry-retry', account_fence=account_fence)
    assert result['panelBindingVerified'] and result['databaseTablesReadLocked']
    verify_capture(paths[3] / 'registry-retry', BOT, PAIR.SOURCE, PAIR.TARGET,
                   PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4-registry-recovery-') as name:
        root = Path(name); root.chmod(0o755)
        binary = root / 'agent'; shutil.copyfile(Path(sys.argv[1]).resolve(), binary); binary.chmod(0o755)
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        FIXTURE.WRITES.journal(root / 'journal'); FIXTURE.fences(root / 'fences')
        for directory in ('gate', 'epochs', 'inbox', 'life'):
            (root / directory).mkdir(mode=0o755)
        for bot in (BOT, PEER):
            set_epoch(bot, root / 'epochs', None, 1)
        manager, _routes, _runtime, _locks = TRACKED.fixture.lifecycle.fixture(root / 'life')
        database, socket, _client = TRACKED.fixture.start_database(root)
        try:
            paths = LIVE.inputs(root, socket)
            account_fence = database_fixture.account_fixture(root, socket, BOT, registered_panel=True)
            account_fence['registry'] = registry_file(root, socket, account_fence['accounts'])
            with FIXTURE.agent(root, binary, socket, access_roots=True,
                               database_registry=account_fence['registry']) as (base, pid):
                token = COORD.grant(BOT, 1)
                code, body = TRACKED.submit(base, token, 'd' * 32, "UPDATE items SET value='saved' WHERE id=1")
                TRACKED.worktrees.expect(code, 202, body)
                assert TRACKED.await_status(base, 'd' * 32, token, 'completed')['affectedRows'] == 1
                manager.stop(BOT, timeout=0)
                prepare(manager, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY,
                        root / 'gate', root / 'fences', root / 'inbox', root / 'epochs', 1)
                exercise(manager, root, base, digest, paths, account_fence, pid)
        finally:
            database.terminate(); database.wait(timeout=15)
    print('agent registry and panel binding protected the recovery capture; peer stayed available')


if __name__ == '__main__':
    main()
