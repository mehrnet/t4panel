#!/usr/bin/env python3
"""Rehearse a guarded import and rollback using two exact CI agent artifacts."""
from contextlib import ExitStack
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile

from t4panel_scheduler_control import control_lock
import test_live_journal_import_fixture as fixture


def load_test():
    path = Path(__file__).with_name('test-journal-import-live.py')
    spec = importlib.util.spec_from_file_location('journal_import_test', path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


TEST = load_test()
BOT, PEER = fixture.BOT, fixture.PEER
LIVE, FIXTURE = fixture.LIVE, fixture.FIXTURE


def digest(path):
    with open(path, 'rb') as binary:
        return hashlib.file_digest(binary, 'sha256').hexdigest()


def replace(target, source):
    staging = target.with_name(target.name + '.next')
    if staging.exists():
        raise RuntimeError('unexpected staged fixture binary')
    shutil.copyfile(source, staging)
    staging.chmod(0o755)
    os.replace(staging, target)


def assert_running(expected):
    pid = int(FIXTURE.command('show', FIXTURE.UNIT, '--property=MainPID', '--value').stdout.strip())
    assert pid > 1 and digest(f'/proc/{pid}/exe') == digest(expected)


def assert_clean(journal):
    for pattern in ('.import-pending', '.import-pending-*', '.bot-import-*.tmp'):
        assert not list(journal.glob(pattern)), f'unresolved journal stage: {pattern}'


def reject_pending_downgrade(root, binary, baseline, candidate, base, expected_marker):
    FIXTURE.command('stop', FIXTURE.UNIT)
    replace(binary, baseline)
    try:
        assert FIXTURE.command('start', FIXTURE.UNIT, check=False).returncode != 0
        assert (root / 'journal' / ('.import-pending-' + BOT)).read_bytes() == expected_marker
    finally:
        replace(binary, candidate)
        FIXTURE.command('reset-failed', FIXTURE.UNIT, check=False)
        FIXTURE.command('start', FIXTURE.UNIT)
        FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))
    assert_running(candidate)


def run(root, baseline, candidate, socket):
    binary, candidate_digest = fixture.setup(root, candidate)
    old_digest = digest(baseline)
    old = root / 'baseline-agent'
    shutil.copyfile(baseline, old)
    old.chmod(0o755)
    baseline = old
    assert candidate_digest != old_digest
    backup, _key, items = fixture.backup(root, socket)
    fixture.reset(root, items)
    session_paths = [root / 'sessions' / (bot + '.cutoff') for bot in (BOT, PEER)]
    session_state = [path.read_bytes() for path in session_paths]
    with fixture.agent(root, baseline, socket, guarded=False) as (base, _pid):
        assert_running(baseline)
        LIVE.denied(lambda: TEST.invoke(root, old_digest, backup, 'a' * 32))
        LIVE.peer_write(base, 'a' * 32)
    with fixture.agent(root, binary, socket, hardened=True) as (base, _pid):
        assert_running(candidate)
        assert [path.read_bytes() for path in session_paths] == session_state
        assert fixture.TRACKED.read(base, PEER, 'a' * 32, fixture.TRACKED.grant(PEER))['status'] == 'completed'
        def interrupt(stage):
            if stage == 'record_linked':
                raise RuntimeError('synthetic interruption during import')
        LIVE.denied(lambda: TEST.invoke(root, candidate_digest, backup, 'b' * 32, fault=interrupt))
        marker = root / 'journal' / ('.import-pending-' + BOT)
        pending = marker.read_bytes()
        TEST.gate_check(root, base, 'b' * 32, True)
        LIVE.peer_write(base, 'c' * 32)
        reject_pending_downgrade(root, binary, baseline, candidate, base, pending)
        TEST.gate_check(root, base, 'b' * 32, True)
        LIVE.peer_write(base, 'd' * 32)
        assert TEST.invoke(root, candidate_digest, backup, 'b' * 32)['records'] == len(items)
        TEST.expected_records(root, items)
        TEST.gate_check(root, base, 'b' * 32, False)
    # Keep both cooperating control locks held across the clean rollback.
    with ExitStack() as locks:
        for bot in sorted((BOT, PEER)):
            locks.enter_context(control_lock(bot, root=root / 'control'))
        assert_clean(root / 'journal')
        with fixture.agent(root, baseline, socket, guarded=False) as (base, _pid):
            assert_running(baseline)
            assert [path.read_bytes() for path in session_paths] == session_state
            TEST.expected_records(root, items)
            TEST.gate_check(root, base, 'b' * 32, False)
            for operation in ('a' * 32, 'c' * 32, 'd' * 32):
                assert fixture.TRACKED.read(base, PEER, operation, fixture.TRACKED.grant(PEER))['status'] == 'completed'
            LIVE.peer_write(base, 'e' * 32)
            assert_clean(root / 'journal')


def main():
    if len(sys.argv) != 3 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and two agent artifacts')
    baseline, candidate = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    with tempfile.TemporaryDirectory(prefix='t4-live-import-upgrade-', dir='/var/lib') as name, \
            tempfile.TemporaryDirectory(prefix='t4-live-import-upgrade-db-') as database_name:
        root = Path(name)
        root.chmod(0o755)
        database, socket, _client = fixture.TRACKED.fixture.start_database(Path(database_name), root / 'mysql.sock')
        try:
            run(root, baseline, candidate, socket)
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('exact agents preserved journal and session state; pending downgrade was rejected')


if __name__ == '__main__':
    main()
