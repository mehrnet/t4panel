#!/usr/bin/env python3
"""Exercise the coordinated recovery command with isolated system paths."""
from contextlib import contextmanager
import grp
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from t4panel_access_epoch import set_epoch
from t4panel_lifecycle import Manager, Readiness
from t4panel_recovery_capture import verify_capture
from t4panel_source_fence import prepare
from t4panel_update_store import UpdateStore


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LIVE = load('cli_live_fixture', 'test-live-recovery-systemd.py')
FIXTURE, TRACKED, PAIR = LIVE.FIXTURE, LIVE.TRACKED, LIVE.PAIR
BOT, PEER = LIVE.BOT, LIVE.PEER
CONFIG = Path('/etc/t4panel-router')
STATE = Path('/var/lib/t4panel-lifecycle')
RUNTIME = Path('/run/t4panel-runtime')
PHP_LOCK = Path('/run/lock') / f't4panel-{BOT}-php.lock'
GROUP = 't4b' + BOT


def config(root):
    value = {'zoneDomain': 'ci.invalid', 'worktreeRoot': str(root / 'trees'), 'runRoot': '/run',
             'readyRoot': str(root / 'ready'), 'listen': '127.0.0.1:8080', 'pidFile': str(root / 'nginx.pid'),
             'policyRoot': str(root / 'policy'), 'configPath': str(root / 'nginx.conf'),
             'appliedPath': str(root / 'applied.json'), 'lockPath': str(root / 'router.lock'),
             'nginxPath': '/usr/sbin/nginx', 'serviceName': 't4panel-router.service'}
    (root / 'applied.json').write_text(json.dumps({'schema': 1, 'policies': {}}))
    (CONFIG / 'router.json').write_text(json.dumps(value))
    return value


@contextmanager
def isolated_runtime(root):
    if any(os.path.lexists(path) for path in (CONFIG, STATE, RUNTIME, PHP_LOCK)):
        raise RuntimeError('refusing to alter an existing system path')
    try:
        grp.getgrnam(GROUP)
    except KeyError:
        pass
    else:
        raise RuntimeError('refusing to alter an existing tenant group')
    if not os.access('/usr/sbin/nginx', os.X_OK):
        raise RuntimeError('the disposable runner requires nginx')
    subprocess.run(['groupadd', '--system', GROUP], check=True)
    created, lock_created = [], False
    try:
        for path in (CONFIG, STATE, RUNTIME):
            path.mkdir(mode=0o755)
            created.append(path)
        gid = grp.getgrnam(GROUP).gr_gid
        directory = RUNTIME / BOT
        directory.mkdir(mode=0o750)
        os.chown(directory, 0, gid)
        execution = directory / 'execution.lock'
        execution.touch(mode=0o640)
        os.chown(execution, 0, gid)
        os.chmod(execution, 0o640)
        lock = os.open(PHP_LOCK, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.close(lock)
        lock_created = True
        readiness = load('cli_readiness', 'public-router-readiness.py')
        manager = Manager(Readiness(readiness, config(root)))
        manager._write_state(BOT, 'stopped')
        manager._ensure_marker(BOT)
        yield manager
    finally:
        if lock_created:
            PHP_LOCK.unlink(missing_ok=True)
        for path in reversed(created):
            if path.exists():
                shutil.rmtree(path)
        subprocess.run(['groupdel', GROUP], check=True)


def command(root, paths, binary_hash, destination, operation, action='capture-coordinated'):
    tree, credentials, key, private = paths
    return [sys.executable, str(Path(__file__).with_name('transfer-recovery-pair.py')), action,
            '--bot-id', BOT, '--source', PAIR.SOURCE, '--target', PAIR.TARGET, '--epoch', str(PAIR.EPOCH),
            '--operation', operation, '--key-file', str(key), '--journal', str(root / 'journal'),
            '--agent-user', 'nobody', '--worktree', str(tree), '--database', 'fence_test',
            '--database-credentials', str(credentials), '--destination', str(private / destination),
            '--agent-unit', FIXTURE.UNIT, '--agent-sha256', binary_hash, '--fences', str(root / 'fences'),
            '--gate-root', str(root / 'gate'), '--inbox-root', str(root / 'inbox'), '--epoch-root', str(root / 'epochs')]


def exercise_commands(root, paths, digest):
    bad = subprocess.run(command(root, paths, digest, 'bad', 'a' * 32), capture_output=True, text=True)
    assert bad.returncode != 0 and not (paths[3] / 'bad').exists()
    good = subprocess.run(command(root, paths, digest, 'good', PAIR.OPERATION),
                          capture_output=True, text=True, timeout=60, check=True)
    result = json.loads(good.stdout)
    assert result['captured'] and result['localFencesHeldDuringCapture']
    assert not result['sourceComplete'] and not result['safeToActivate']
    verify_capture(paths[3] / 'good', BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    full = subprocess.run(command(root, paths, digest, 'full', PAIR.OPERATION, 'capture-with-inbox'),
                          capture_output=True, text=True, timeout=60, check=True)
    result = json.loads(full.stdout)
    assert result['captured'] and result['inboxIncluded'] and not result['safeToActivate']
    verify = [sys.executable, str(Path(__file__).with_name('transfer-recovery-pair.py')), 'verify-with-inbox',
              '--bot-id', BOT, '--source', PAIR.SOURCE, '--target', PAIR.TARGET,
              '--epoch', str(PAIR.EPOCH), '--operation', PAIR.OPERATION, '--key-file', str(paths[2]),
              '--capture-dir', str(paths[3] / 'full')]
    report = subprocess.run(verify, capture_output=True, text=True, timeout=60, check=True)
    assert json.loads(report.stdout)['inboxTotal'] == 1


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4-coordinated-cli-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        FIXTURE.WRITES.journal(root / 'journal')
        FIXTURE.fences(root / 'fences')
        for directory in ('gate', 'epochs', 'inbox'):
            (root / directory).mkdir(mode=0o755)
        for bot in (BOT, PEER):
            set_epoch(bot, root / 'epochs', None, 1)
        UpdateStore.provision(BOT, root / 'inbox')
        store = UpdateStore(BOT, root / 'inbox')
        try:
            store.enqueue({'update_id': 42})
        finally:
            store.close()
        database, socket, _client = TRACKED.fixture.start_database(root)
        try:
            paths = LIVE.inputs(root, socket)
            with isolated_runtime(root) as manager, FIXTURE.agent(root, binary, socket, access_roots=True):
                prepare(manager, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY,
                        root / 'gate', root / 'fences', root / 'inbox', root / 'epochs', 1)
                exercise_commands(root, paths, digest)
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('packaged coordinated capture command passed on isolated system paths')


if __name__ == '__main__':
    main()
