#!/usr/bin/env python3
"""Synthetic backup and isolated agent setup for live journal import tests."""
from contextlib import contextmanager
import hashlib
import importlib.util
import os
from pathlib import Path
import pwd
import shutil
from unittest.mock import patch

import t4panel_live_journal_format as wire
import t4panel_session_backup_format as session_wire
import t4panel_stopped_backup_set as stopped
from t4panel_update_snapshot import _write


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LIVE = load('import_live_fixture', 'test-live-recovery-systemd.py')
SEALED = load('import_sealed_fixture', 'test-sealed-test-backup.py')
SESSION = load('import_session_fixture', 'provision-session-revocation.py')
FIXTURE, TRACKED, PAIR = LIVE.FIXTURE, LIVE.TRACKED, LIVE.PAIR
BOT, PEER, KEY = LIVE.BOT, LIVE.PEER, SEALED.KEY
BACKUP_OP = 'a' * 32


def entry(operation, status, affected):
    return FIXTURE.WRITES.entry(BOT, operation, status, affected)


def backup(root, socket):
    private = root / 'private'
    private.mkdir(mode=0o700)
    key = private / 'key'
    key.write_bytes(KEY); key.chmod(0o600)
    source, _head = SEALED.fixture(private, socket, key)
    items = [entry('1' * 32, 'completed', 1), entry('2' * 32, 'indeterminate', None),
             entry('3' * 32, 'unconfirmed', None)]
    _write(source / 'journal.json', wire.build(BOT, PAIR.SOURCE, BACKUP_OP, stopped.journal_key(KEY), items))
    _write(source / 'session.json', session_wire.build(BOT, PAIR.SOURCE, BACKUP_OP, stopped.session_key(KEY), 0, 1))
    (source / 'set.json').write_bytes(stopped.make(source, BOT, BACKUP_OP, KEY, 123456,
        defaults={'characterSet': 'utf8mb4', 'collation': 'utf8mb4_general_ci'}, base_table_count=4,
        journal_zone=PAIR.SOURCE, session_included=True))
    return source, key, items


def setup(root, binary):
    root.chmod(0o755)
    target = root / 'agent'
    shutil.copyfile(binary, target)
    target.chmod(0o755)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    FIXTURE.WRITES.journal(root / 'journal')
    FIXTURE.fences(root / 'fences')
    sessions, seals, gate, control = (root / name for name in ('sessions', 'seals', 'gate', 'control'))
    sessions.mkdir(mode=0o700); seals.mkdir(mode=0o700)
    gate.mkdir(mode=0o755); control.mkdir(mode=0o755)
    account = pwd.getpwnam('nobody')
    os.chown(sessions, account.pw_uid, account.pw_gid)
    for bot in (BOT, PEER):
        SESSION.provision(sessions, bot, account.pw_uid, account.pw_gid, seals=seals)
    marker = gate / (BOT + '.denied')
    marker.touch(mode=0o644); marker.chmod(0o644)
    return target, digest


@contextmanager
def agent(root, binary, socket):
    TRACKED.ZONE = PAIR.TARGET
    original = FIXTURE.configure
    def configure(*args, **kwargs):
        port, env = original(*args, **kwargs)
        with env.open('a') as output:
            output.write(f"T4PANEL_AGENT_ACCESS_GATE_ROOT='{root / 'gate'}'\n")
        return port, env
    with patch.object(FIXTURE, 'configure', side_effect=configure):
        with FIXTURE.agent(root, binary, socket, session_root=root / 'sessions') as running:
            yield running


def reset(root, items):
    journal = root / 'journal'
    assert not (journal / ('.import-pending-' + BOT)).exists()
    for path in journal.glob(BOT + '.*.json'):
        path.unlink()
    FIXTURE.WRITES.populate(journal, items[0])
