#!/usr/bin/env python3
"""Rehearse private journal snapshots against an isolated real agent and MariaDB."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
from threading import Event, Thread
from unittest.mock import patch

import t4panel_live_journal_format as wire
import t4panel_live_journal_snapshot as snapshot


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


LIVE = load('snapshot_live_fixture', 'test-live-recovery-systemd.py')
SESSION = load('snapshot_session_provision', 'provision-session-revocation.py')
FIXTURE, TRACKED, PAIR = LIVE.FIXTURE, LIVE.TRACKED, LIVE.PAIR
BOT, PEER = LIVE.BOT, LIVE.PEER
SNAPSHOT = '1' * 32


def take(root, digest, key, identifier=SNAPSHOT, **kwargs):
    return snapshot.capture(BOT, PAIR.SOURCE, identifier, key, root / 'journal', FIXTURE.WRITES.UID,
        root / 'snapshots', unit=FIXTURE.UNIT, expected_agent=digest, fences=root / 'fences',
        session_root=root / 'sessions', **kwargs)


def preconditions(root, digest, key):
    LIVE.denied(lambda: take(root, '0' * 64, key))
    LIVE.denied(lambda: take(root, digest, key, '../invalid'))
    seal = root / 'fences' / (BOT + '.seal')
    moved = root / 'fences' / (BOT + '.fixture-seal')
    seal.rename(moved)
    try:
        LIVE.denied(lambda: take(root, digest, key))
    finally:
        moved.rename(seal)
    assert list((root / 'snapshots').iterdir()) == []


def held_capture(root, base, digest, key):
    entered, release, result = Event(), Event(), []
    def held():
        entered.set()
        if not release.wait(25):
            raise TimeoutError('snapshot fixture was not released')
    def worker():
        try:
            result.append(take(root, digest, key, before_publish=held))
        except Exception as error:
            result.append(error)
    thread = Thread(target=worker, daemon=True)
    thread.start()
    try:
        if not entered.wait(25):
            if result and isinstance(result[0], Exception):
                raise result[0]
            raise AssertionError('snapshot did not acquire the target fence')
        first = TRACKED.grant(BOT)
        code, body = TRACKED.submit(base, first, 'd' * 32, "UPDATE items SET value='blocked' WHERE id=1")
        TRACKED.worktrees.expect(code, 503, body)
        LIVE.peer_write(base)
    finally:
        release.set()
        thread.join(timeout=45)
    assert not thread.is_alive() and len(result) == 1
    if isinstance(result[0], Exception):
        raise result[0]
    assert result[0] == {'botId': BOT, 'snapshotId': SNAPSHOT, 'records': 2, 'captured': True,
                         'sourceComplete': False, 'safeToActivate': False}
    TRACKED.read(base, BOT, 'd' * 32, first, 404)


def verify_format(root, key):
    path = root / 'snapshots' / f'journal-{BOT}-{SNAPSHOT}.json'
    data = path.read_bytes()
    assert path.stat().st_mode & 0o777 == 0o600 and path.stat().st_uid == 0
    report = wire.verify(data, BOT, PAIR.SOURCE, SNAPSHOT, PAIR.KEY)
    assert [(entry['operationId'], entry['status']) for entry in report['records']] == [
        ('a' * 32, 'completed'), ('b' * 32, 'unconfirmed')]
    assert PEER.encode() not in data and b'UPDATE ' not in data
    LIVE.denied(lambda: take(root, hashlib.sha256((root / 'agent').read_bytes()).hexdigest(), key))
    assert path.read_bytes() == data
    for bot, zone, identifier, secret in ((PEER, PAIR.SOURCE, SNAPSHOT, PAIR.KEY),
            (BOT, PAIR.TARGET, SNAPSHOT, PAIR.KEY), (BOT, PAIR.SOURCE, '2' * 32, PAIR.KEY),
            (BOT, PAIR.SOURCE, SNAPSHOT, b'x' * 32)):
        LIVE.denied(lambda: wire.verify(data, bot, zone, identifier, secret))
    changed = json.loads(data)
    changed['records'][0]['affectedRows'] = 999
    LIVE.denied(lambda: wire.verify(wire.encoded(changed), BOT, PAIR.SOURCE, SNAPSHOT, PAIR.KEY))
    changed['tag'] = 'é' * 64
    LIVE.denied(lambda: wire.verify(wire.encoded(changed), BOT, PAIR.SOURCE, SNAPSHOT, PAIR.KEY))
    records = report['records']
    LIVE.denied(lambda: wire.build(BOT, PAIR.SOURCE, SNAPSHOT, PAIR.KEY, [records[0], records[0]]))
    LIVE.denied(lambda: wire.build(BOT, PAIR.SOURCE, SNAPSHOT, PAIR.KEY, list(reversed(records))))
    LIVE.denied(lambda: wire.verify(data + b' ', BOT, PAIR.SOURCE, SNAPSHOT, PAIR.KEY))


def changed_record(root, digest, key):
    path = root / 'journal' / f"{BOT}.{'b' * 32}.json"
    original = path.read_bytes()
    def change():
        altered = json.loads(original)
        altered['digest'] = 'f' * 64
        path.write_bytes(wire.encoded(altered))
    try:
        LIVE.denied(lambda: take(root, digest, key, '2' * 32, before_publish=change))
    finally:
        path.write_bytes(original)
    assert not (root / 'snapshots' / f"journal-{BOT}-{'2' * 32}.json").exists()


def changed_import(root, digest, key):
    marker = root / 'journal' / '.import-pending'
    def create_marker():
        marker.write_bytes(b'synthetic interrupted import')
        marker.chmod(0o600)
    try:
        LIVE.denied(lambda: take(root, digest, key, '4' * 32, before_publish=create_marker))
    finally:
        marker.unlink(missing_ok=True)
    assert not (root / 'snapshots' / f"journal-{BOT}-{'4' * 32}.json").exists()


def interrupted_publication(root, digest, key):
    record = root / 'journal' / f"{BOT}.{'b' * 32}.json"
    original, link = record.read_bytes(), os.link
    def link_then_change(*args, **kwargs):
        link(*args, **kwargs)
        changed = json.loads(original)
        changed['digest'] = 'f' * 64
        record.write_bytes(wire.encoded(changed))
    try:
        with patch.object(snapshot.os, 'link', side_effect=link_then_change):
            LIVE.denied(lambda: take(root, digest, key, '5' * 32))
    finally:
        record.write_bytes(original)
    # A linked file without a successful return is ambiguous and must be quarantined.
    path = root / 'snapshots' / f"journal-{BOT}-{'5' * 32}.json"
    assert path.is_file() and wire.verify(path.read_bytes(), BOT, PAIR.SOURCE, '5' * 32, PAIR.KEY)
    assert not list((root / 'snapshots').glob('.journal-snapshot-*'))


def command_capture(root, digest, key):
    identifier = '6' * 32
    base = [sys.executable, str(Path(__file__).with_name('live-write-journal.py'))]
    shared = ['--bot-id', BOT, '--zone', PAIR.SOURCE, '--snapshot-id', identifier, '--key-file', str(key)]
    take_args = ['--journal', str(root / 'journal'), '--agent-user', 'nobody', '--agent-unit', FIXTURE.UNIT,
                 '--agent-sha256', digest, '--fences', str(root / 'fences'), '--session-root', str(root / 'sessions'),
                 '--destination', str(root / 'snapshots')]
    output = subprocess.run(base + ['capture'] + shared + take_args, capture_output=True, check=True, timeout=30)
    assert json.loads(output.stdout)['captured']
    path = root / 'snapshots' / f'journal-{BOT}-{identifier}.json'
    output = subprocess.run(base + ['verify'] + shared + ['--snapshot-file', str(path)],
                            capture_output=True, check=True, timeout=10)
    value = json.loads(output.stdout)
    assert value['authenticated'] and value['records'] == 2 and not value['safeToActivate']


def changed_agent(root, digest, key):
    def restart():
        FIXTURE.command('restart', FIXTURE.UNIT)
    LIVE.denied(lambda: take(root, digest, key, '3' * 32, before_publish=restart))
    assert not (root / 'snapshots' / f"journal-{BOT}-{'3' * 32}.json").exists()


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    TRACKED.ZONE = PAIR.SOURCE
    with tempfile.TemporaryDirectory(prefix='t4-live-journal-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        FIXTURE.WRITES.journal(root / 'journal')
        FIXTURE.WRITES.populate(root / 'journal', FIXTURE.WRITES.entry(BOT, 'b' * 32, 'unconfirmed', None))
        FIXTURE.fences(root / 'fences')
        sessions, seals, destination = root / 'sessions', root / 'seals', root / 'snapshots'
        for path in (sessions, seals, destination):
            path.mkdir(mode=0o700)
        account = pwd.getpwnam('nobody')
        os.chown(sessions, account.pw_uid, account.pw_gid)
        for bot in (BOT, PEER):
            SESSION.provision(sessions, bot, account.pw_uid, account.pw_gid, seals=seals)
        database, socket, _client = TRACKED.fixture.start_database(root)
        try:
            _tree, _credentials, key, _private = LIVE.inputs(root, socket)
            with FIXTURE.agent(root, binary, socket, session_root=sessions) as (base, pid):
                preconditions(root, digest, key)
                first = TRACKED.grant(BOT)
                code, body = TRACKED.submit(base, first, 'a' * 32, "UPDATE items SET value='7' WHERE id=1")
                TRACKED.worktrees.expect(code, 202, body)
                assert TRACKED.await_status(base, 'a' * 32, first, 'completed')['affectedRows'] == 1
                held_capture(root, base, digest, key)
                assert int(FIXTURE.command('show', FIXTURE.UNIT, '--property=MainPID', '--value').stdout) == pid
                verify_format(root, key)
                changed_record(root, digest, key)
                changed_import(root, digest, key)
                interrupted_publication(root, digest, key)
                command_capture(root, digest, key)
                changed_agent(root, digest, key)
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('live journal snapshot preserved outcomes, bot fencing, peer availability and failure boundaries')


if __name__ == '__main__':
    main()
