#!/usr/bin/env python3
"""Exercise bot-fenced capture with a real agent, systemd and disposable MariaDB."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
from unittest.mock import patch

import t4panel_live_recovery as live
from t4panel_live_agent_identity import AgentIdentity
from t4panel_recovery_capture import verify_capture


def module(name, filename):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


FIXTURE = module('live_fixture', 'test-live-recovery-fixture.py')
PAIR = module('pair_fixture', 'test-recovery-pair.py')
TRACKED = FIXTURE.TRACKED
BOT, PEER = TRACKED.FIRST, TRACKED.PEER


def inputs(root, socket):
    private = root / 'private'
    private.mkdir(mode=0o700)
    tree = private / 'tree'
    tree.mkdir(mode=0o700)
    (tree / 'config.php').write_text('private synthetic config\n')
    credentials, key = private / 'database.cnf', private / 'key'
    credentials.write_text(f'[client]\nuser=root\nsocket={socket}\n')
    credentials.chmod(0o600)
    key.write_bytes(PAIR.KEY)
    key.chmod(0o600)
    return tree, credentials, key, private


def take(root, binary_hash, paths, name):
    tree, credentials, key, private = paths
    return live.capture_live(BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, key,
        root / 'journal', FIXTURE.WRITES.UID, tree, 'fence_test', credentials, private / name,
        unit=FIXTURE.UNIT, expected_agent=binary_hash, fences=root / 'fences')


def denied(callback):
    try:
        callback()
    except (ValueError, RuntimeError, OSError):
        return
    raise AssertionError('unsafe live capture was accepted')


def check_preconditions(root, binary_hash, paths):
    denied(lambda: take(root, '0' * 64, paths, 'bad-binary'))
    with (root / 'fences' / (BOT + '.lock')).open('rb') as held:
        fcntl.flock(held, fcntl.LOCK_SH | fcntl.LOCK_NB)
        denied(lambda: take(root, binary_hash, paths, 'busy'))
    assert not (paths[3] / 'bad-binary').exists() and not (paths[3] / 'busy').exists()
    seal = root / 'fences' / (BOT + '.seal')
    moved = root / 'fences' / (BOT + '.fixture-seal')
    seal.rename(moved)
    try:
        denied(lambda: take(root, binary_hash, paths, 'missing-seal'))
        assert not (paths[3] / 'missing-seal').exists()
    finally:
        moved.rename(seal)


def peer_write(base):
    token, operation = TRACKED.grant(PEER), 'c' * 32
    code, body = TRACKED.call(base, 'POST', PEER, '', token,
        {'operationId': operation, 'sql': "UPDATE items SET value='peer-updated' WHERE id=1", 'confirmWrite': True})
    TRACKED.worktrees.expect(code, 202, body)
    for _ in range(100):
        if TRACKED.read(base, PEER, operation, token)['status'] == 'completed':
            return
        time.sleep(0.1)
    raise AssertionError('peer write did not finish during the target capture')


def exercise_capture(root, base, binary_hash, paths):
    first, operation = TRACKED.grant(BOT), 'a' * 32
    code, body = TRACKED.submit(base, first, operation, "UPDATE items SET value='7' WHERE id=1")
    TRACKED.worktrees.expect(code, 202, body)
    assert TRACKED.await_status(base, operation, first, 'completed')['affectedRows'] == 1
    started, release, result = Event(), Event(), []
    original = live.capture.backup.create
    def held_backup(*args, **kwargs):
        started.set()
        if not release.wait(15):
            raise TimeoutError('capture fixture was not released')
        return original(*args, **kwargs)
    def task():
        try:
            result.append(take(root, binary_hash, paths, 'captured'))
        except Exception as error:
            result.append(error)
    with patch.object(live.capture.backup, 'create', side_effect=held_backup):
        worker = Thread(target=task, daemon=True)
        worker.start()
        try:
            if not started.wait(15):
                if result and isinstance(result[0], Exception):
                    raise result[0]
                raise AssertionError('capture did not acquire the target fence')
            code, body = TRACKED.submit(base, first, 'b' * 32, "UPDATE items SET value='blocked' WHERE id=1")
            TRACKED.worktrees.expect(code, 503, body)
            peer_write(base)
        finally:
            release.set()
            worker.join(timeout=30)
    assert not worker.is_alive() and len(result) == 1
    if isinstance(result[0], Exception):
        raise result[0]
    assert result[0]['captured'] and not result[0]['sourceComplete'] and not result[0]['safeToActivate']
    snapshot, _receipt = verify_capture(paths[3] / 'captured', BOT, PAIR.SOURCE, PAIR.TARGET,
                                         PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    assert PEER.encode() not in snapshot
    records = json.loads(snapshot)['records']
    assert len(records) == 1 and records[0]['operationId'] == operation and records[0]['status'] == 'completed'


def command_capture(root, binary_hash, paths):
    tree, credentials, key, private = paths
    command = [sys.executable, str(Path(live.__file__).with_name('transfer-recovery-pair.py')), 'capture-live',
               '--bot-id', BOT, '--source', PAIR.SOURCE, '--target', PAIR.TARGET, '--epoch', str(PAIR.EPOCH),
               '--operation', PAIR.OPERATION, '--key-file', str(key), '--journal', str(root / 'journal'),
               '--agent-user', 'nobody', '--worktree', str(tree), '--database', 'fence_test',
               '--database-credentials', str(credentials), '--destination', str(private / 'cli-capture'),
               '--agent-unit', FIXTURE.UNIT, '--agent-sha256', binary_hash, '--fences', str(root / 'fences')]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=True)
    value = json.loads(result.stdout)
    assert value['captured'] and not value['sourceComplete'] and not value['safeToActivate']


def active_write_fences_capture(root, base, binary_hash, paths):
    token, operation = TRACKED.grant(BOT), 'd' * 32
    code, body = TRACKED.submit(base, token, operation, "UPDATE items SET value=CONCAT('slow',SLEEP(8)) WHERE id=1")
    TRACKED.worktrees.expect(code, 202, body)
    for _ in range(100):
        fd = os.open(root / 'fences' / (BOT + '.lock'), os.O_RDONLY | os.O_CLOEXEC)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                break
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
        time.sleep(0.05)
    else:
        raise AssertionError('agent did not hold the target fence during the write')
    denied(lambda: take(root, binary_hash, paths, 'active-write'))
    assert not (paths[3] / 'active-write').exists()
    assert TRACKED.await_status(base, operation, token, 'completed')['affectedRows'] == 1


def replaced_fence_rejects_capture(root, binary_hash, paths):
    started, release, result = Event(), Event(), []
    original = live.capture.backup.create
    fences, previous = root / 'fences', root / 'fences.previous'
    def held_backup(*args, **kwargs):
        started.set()
        if not release.wait(15):
            raise TimeoutError('capture fixture was not released')
        return original(*args, **kwargs)
    def task():
        try:
            result.append(take(root, binary_hash, paths, 'replaced-fence'))
        except Exception as error:
            result.append(error)
    with patch.object(live.capture.backup, 'create', side_effect=held_backup):
        worker = Thread(target=task, daemon=True)
        worker.start()
        moved = False
        try:
            if not started.wait(15):
                if result and isinstance(result[0], Exception):
                    raise result[0]
                raise AssertionError('capture did not acquire the target fence')
            fences.rename(previous)
            moved = True
            fences.mkdir(mode=0o750)
            release.set()
            worker.join(timeout=30)
            assert not worker.is_alive() and len(result) == 1
            assert isinstance(result[0], ValueError) and str(result[0]) == 'mutation fence directory changed'
            assert not (paths[3] / 'replaced-fence').exists()
        finally:
            release.set()
            worker.join(timeout=30)
            if moved:
                if fences.exists():
                    fences.rmdir()
                previous.rename(fences)


def reject_agent_restart(root, binary_hash):
    identity = AgentIdentity(FIXTURE.UNIT, binary_hash, root / 'journal', root / 'fences', FIXTURE.WRITES.UID)
    FIXTURE.command('restart', FIXTURE.UNIT)
    fd = os.open(root / 'journal' / '.agent.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        denied(lambda: identity.verify(fd))
    finally:
        os.close(fd)


def reject_unsealed_agent(root, binary_hash, base):
    env = root / 'agent.env'
    content = env.read_text()
    assert content.count("T4PANEL_AGENT_MUTATION_FENCE_SEALS='1'") == 1
    env.write_text(content.replace("T4PANEL_AGENT_MUTATION_FENCE_SEALS='1'",
                                   "T4PANEL_AGENT_MUTATION_FENCE_SEALS='0'"))
    FIXTURE.command('restart', FIXTURE.UNIT)
    FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))
    identity = AgentIdentity(FIXTURE.UNIT, binary_hash, root / 'journal', root / 'fences', FIXTURE.WRITES.UID)
    fd = os.open(root / 'journal' / '.agent.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        try:
            identity.verify(fd)
        except RuntimeError as error:
            assert str(error) == 'agent is not configured for sealed journal capture'
        else:
            raise AssertionError('agent without sealed fences was accepted')
    finally:
        os.close(fd)


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4-live-recovery-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        binary_hash = hashlib.sha256(binary.read_bytes()).hexdigest()
        FIXTURE.WRITES.journal(root / 'journal')
        FIXTURE.fences(root / 'fences')
        database, socket, _client = TRACKED.fixture.start_database(root)
        try:
            paths = inputs(root, socket)
            with FIXTURE.agent(root, binary, socket) as (base, pid):
                check_preconditions(root, binary_hash, paths)
                exercise_capture(root, base, binary_hash, paths)
                active_write_fences_capture(root, base, binary_hash, paths)
                replaced_fence_rejects_capture(root, binary_hash, paths)
                command_capture(root, binary_hash, paths)
                assert int(FIXTURE.command('show', FIXTURE.UNIT, '--property=MainPID', '--value').stdout) == pid
                reject_agent_restart(root, binary_hash)
                reject_unsealed_agent(root, binary_hash, base)
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('live capture passed agent identity, bot write fencing and peer availability')


if __name__ == '__main__':
    main()
