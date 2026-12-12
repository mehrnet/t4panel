#!/usr/bin/env python3
"""Rehearse resumable bot-scoped imports with isolated agents and MariaDB."""
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from threading import Event, Thread

from t4panel_access_gate import change as change_gate
import t4panel_live_journal_import as importer
import test_live_journal_import_fixture as fixture

BOT, PEER, KEY = fixture.BOT, fixture.PEER, fixture.KEY
LIVE, FIXTURE, TRACKED, PAIR = fixture.LIVE, fixture.FIXTURE, fixture.TRACKED, fixture.PAIR


def invoke(root, digest, backup, operation, **kwargs):
    return importer.import_backup(BOT, PAIR.SOURCE, PAIR.TARGET, fixture.BACKUP_OP, operation, KEY, backup,
        unit=FIXTURE.UNIT, expected_agent=digest, owner=FIXTURE.WRITES.UID, journal_root=root / 'journal',
        fences=root / 'fences', gate_root=root / 'gate', session_root=root / 'sessions',
        control_root=root / 'control', policy_path=root / 'policy' / 'compatible.json',
        attestation_root=root / 'attestation', **kwargs)


def expected_records(root, items):
    for item in items:
        path = root / 'journal' / f"{BOT}.{item['operationId']}.json"
        assert json.loads(path.read_bytes()) == item
    assert not list((root / 'journal').glob('.bot-import-' + BOT + '-*.tmp'))
    assert not list((root / 'journal').glob('.bot-import-marker-' + BOT + '-*.tmp'))
    assert not (root / 'journal' / ('.import-pending-' + BOT)).exists()


def gate_check(root, base, operation, expect_blocked):
    gate = root / 'gate' / (BOT + '.denied')
    gate.unlink()
    try:
        token = TRACKED.grant(BOT)
        code, body = TRACKED.call(base, 'GET', BOT, '/history', token)
        TRACKED.worktrees.expect(code, 503 if expect_blocked else 200, body)
    finally:
        gate.touch(mode=0o644); gate.chmod(0o644)


def interruption(root, base, digest, backup, items, stage, index):
    fixture.reset(root, items)
    operation = f'{index:032x}'
    def fail(current):
        if current == stage:
            raise RuntimeError('synthetic interruption')
    LIVE.denied(lambda: invoke(root, digest, backup, operation, fault=fail))
    pending = (root / 'journal' / ('.import-pending-' + BOT)).exists()
    assert pending == (stage not in ('marker_staged', 'marker_removed'))
    if pending:
        gate_check(root, base, operation, True)
    LIVE.peer_write(base, 'c' * 31 + format(index, 'x'))
    result = invoke(root, digest, backup, operation)
    assert result['records'] == len(items) and not result['safeToActivate'] and not result['backupFullyVerified']
    expected_records(root, items)
    gate_check(root, base, operation, False)


def held_import(root, base, digest, backup, items):
    fixture.reset(root, items)
    started, release, result = Event(), Event(), []
    def pause(stage):
        if stage == 'marker_sealed':
            started.set()
            if not release.wait(25):
                raise TimeoutError('live import fixture was not released')
    def run():
        try:
            result.append(invoke(root, digest, backup, 'd' * 32, fault=pause))
        except Exception as error:
            result.append(error)
    thread = Thread(target=run, daemon=True)
    thread.start()
    try:
        if not started.wait(25):
            if result and isinstance(result[0], Exception):
                raise result[0]
            raise AssertionError('live import did not acquire its fences')
        LIVE.denied(lambda: change_gate(BOT, root / 'gate', False, control_root=root / 'control'))
        LIVE.peer_write(base, 'e' * 32)
    finally:
        release.set()
        thread.join(timeout=45)
    assert not thread.is_alive() and len(result) == 1
    if isinstance(result[0], Exception):
        raise result[0]
    assert result[0]['imported'] == 2
    expected_records(root, items)


def killed_import(root, base, digest, backup, items):
    fixture.reset(root, items)
    operation = 'f' * 32
    child = os.fork()
    if child == 0:
        def kill(stage):
            if stage == 'record_linked':
                os.kill(os.getpid(), signal.SIGKILL)
        try:
            invoke(root, digest, backup, operation, fault=kill)
        finally:
            os._exit(2)
    _, status = os.waitpid(child, 0)
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL
    assert (root / 'journal' / ('.import-pending-' + BOT)).exists()
    FIXTURE.command('restart', FIXTURE.UNIT)
    FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))
    gate_check(root, base, operation, True)
    LIVE.peer_write(base, '9' * 32)
    assert invoke(root, digest, backup, operation)['records'] == len(items)
    expected_records(root, items)


def invalid_inputs(root, digest, backup, items):
    fixture.reset(root, items)
    operation = '4' * 32
    journal = backup / 'journal.json'
    data = journal.read_bytes()
    journal.write_bytes(data + b' ')
    try:
        LIVE.denied(lambda: invoke(root, digest, backup, operation))
    finally:
        journal.write_bytes(data)
    conflict = dict(items[1], digest='f' * 64)
    FIXTURE.WRITES.populate(root / 'journal', conflict)
    try:
        LIVE.denied(lambda: invoke(root, digest, backup, operation))
    finally:
        (root / 'journal' / f"{BOT}.{items[1]['operationId']}.json").unlink()
    marker = root / 'journal' / ('.import-pending-' + BOT)
    marker.write_bytes(b'different operation'); marker.chmod(0o600)
    try:
        LIVE.denied(lambda: invoke(root, digest, backup, operation))
        assert marker.read_bytes() == b'different operation'
    finally:
        marker.unlink()
    attestation = root / 'attestation' / 'current.json'
    hidden = root / 'attestation' / 'previous.json'
    attestation.rename(hidden)
    try:
        LIVE.denied(lambda: invoke(root, digest, backup, operation))
        assert not marker.exists()
    finally:
        hidden.rename(attestation)
    fixture.changed_policy(root, digest, lambda: invoke(root, digest, backup, operation))
    assert not marker.exists()


def incompatible_restart(root, base, digest, backup, items):
    fixture.reset(root, items)
    operation = '7' * 32
    def interrupt(stage):
        if stage == 'marker_sealed':
            raise RuntimeError('synthetic interruption')
    LIVE.denied(lambda: invoke(root, digest, backup, operation, fault=interrupt))
    policy = root / 'policy' / 'compatible.json'
    original = policy.read_bytes()
    policy.write_text(json.dumps({'schema': 1, 'compatibleSha256': ['0' * 64]}))
    try:
        assert FIXTURE.command('restart', FIXTURE.UNIT, check=False).returncode != 0
    finally:
        policy.write_bytes(original)
        FIXTURE.command('start', FIXTURE.UNIT)
        FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))
    gate_check(root, base, operation, True)
    LIVE.peer_write(base, '8' * 32)
    assert invoke(root, digest, backup, operation)['records'] == len(items)
    expected_records(root, items)


def reboot_attestation(root, base, digest, backup):
    attestation = root / 'attestation'
    shutil.rmtree(attestation)
    LIVE.denied(lambda: invoke(root, digest, backup, 'f' * 32))
    attestation.symlink_to(root / 'policy', target_is_directory=True)
    try:
        assert FIXTURE.command('restart', FIXTURE.UNIT, check=False).returncode != 0
    finally:
        attestation.unlink()
    attestation.mkdir(mode=0o755)
    attestation.chmod(0o755)
    try:
        FIXTURE.command('reset-failed', FIXTURE.UNIT, check=False)
        assert FIXTURE.command('start', FIXTURE.UNIT, check=False).returncode != 0
        assert stat.S_IMODE(attestation.stat().st_mode) == 0o755
    finally:
        attestation.rmdir()
    FIXTURE.command('reset-failed', FIXTURE.UNIT, check=False)
    FIXTURE.command('start', FIXTURE.UNIT)
    FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))
    assert attestation.stat().st_uid == 0 and stat.S_IMODE(attestation.stat().st_mode) == 0o700
    assert invoke(root, digest, backup, 'f' * 32)['imported'] == 0
    LIVE.peer_write(base, '6' * 32)


def command(root, digest, backup, key):
    args = [sys.executable, str(Path(__file__).with_name('import-live-test-journal.py')),
        '--bot-id', BOT, '--source-zone', PAIR.SOURCE, '--target-zone', PAIR.TARGET,
        '--backup-operation', fixture.BACKUP_OP, '--operation', 'f' * 32, '--key-file', str(key),
        '--backup', str(backup), '--agent-unit', FIXTURE.UNIT, '--agent-sha256', digest,
        '--agent-user', 'nobody', '--journal-root', str(root / 'journal'), '--fences', str(root / 'fences'),
        '--gate-root', str(root / 'gate'), '--session-root', str(root / 'sessions'), '--control-root', str(root / 'control'),
        '--policy-path', str(root / 'policy' / 'compatible.json'), '--attestation-root', str(root / 'attestation')]
    value = json.loads(subprocess.run(args, check=True, capture_output=True, timeout=60).stdout)
    assert value['records'] == 3 and value['imported'] == 0 and not value['safeToActivate']


def main():
    if len(sys.argv) not in (2, 3) or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    old = len(sys.argv) == 3 and sys.argv[2] == '--expect-old'
    with tempfile.TemporaryDirectory(prefix='t4-live-import-', dir='/opt') as name, \
            tempfile.TemporaryDirectory(prefix='t4-live-import-db-') as database_name:
        root = Path(name)
        binary, digest = fixture.setup(root, Path(sys.argv[1]).resolve())
        database, socket, _client = TRACKED.fixture.start_database(Path(database_name), root / 'mysql.sock')
        try:
            backup, key, items = fixture.backup(root, socket)
            if old:
                fixture.reject_old_start(root, binary, socket)
            with fixture.agent(root, binary, socket, guarded=not old, hardened=not old) as (base, _pid):
                fixture.reset(root, items)
                if old:
                    LIVE.denied(lambda: invoke(root, digest, backup, 'a' * 32))
                    marker = root / 'journal' / ('.import-pending-' + BOT)
                    assert not marker.exists()
                    marker.write_bytes(b'synthetic pending marker'); marker.chmod(0o600)
                    try:
                        # The old agent ignores this marker; it must never be used as a fallback.
                        gate_check(root, base, 'a' * 32, False)
                    finally:
                        marker.unlink()
                    LIVE.peer_write(base)
                else:
                    invalid_inputs(root, digest, backup, items)
                    stages = ('marker_staged', 'marker_linked', 'marker_sealed', 'record_staged',
                              'record_linked', 'record_sealed', 'before_complete', 'marker_removed')
                    for index, stage in enumerate(stages):
                        interruption(root, base, digest, backup, items, stage, index)
                    held_import(root, base, digest, backup, items)
                    incompatible_restart(root, base, digest, backup, items)
                    killed_import(root, base, digest, backup, items)
                    command(root, digest, backup, key)
                    reboot_attestation(root, base, digest, backup)
            if not old:
                with fixture.agent(root, binary, socket, guarded=False) as (base, _pid):
                    fixture.reset(root, items)
                    LIVE.denied(lambda: invoke(root, digest, backup, 'b' * 32))
                    assert not (root / 'journal' / ('.import-pending-' + BOT)).exists()
                    LIVE.peer_write(base)
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('live journal import preserved peer access and recovered interruption boundaries')


if __name__ == '__main__':
    main()
