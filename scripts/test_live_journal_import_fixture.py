#!/usr/bin/env python3
"""Synthetic backup and isolated agent setup for live journal import tests."""
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shutil
import stat
import subprocess
from unittest.mock import patch

import t4panel_live_journal_format as wire
import t4panel_backup_inventory as objects
import t4panel_backup_rows as rows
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
    client = ['mariadb', '--no-defaults', f'--socket={socket}', '-uroot', '--batch', '--skip-column-names']
    (source / 'set.json').write_bytes(stopped.make(source, BOT, BACKUP_OP, KEY, 123456,
        defaults={'characterSet': 'utf8mb4', 'collation': 'utf8mb4_general_ci'}, base_table_count=4,
        journal_zone=PAIR.SOURCE, session_included=True,
        object_inventory=objects.read(client, 'source_db'),
        row_inventory=rows.read(client, 'source_db', rows.tables(client, 'source_db'))))
    return source, key, items


def setup(root, binary):
    root.chmod(0o755)
    target = root / 'agent'
    shutil.copyfile(binary, target)
    target.chmod(0o755)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    policy, attestation = root / 'policy', root / 'attestation'
    policy.mkdir(mode=0o700); attestation.mkdir(mode=0o700)
    (policy / 'compatible.json').write_text(json.dumps({'schema': 1, 'compatibleSha256': [digest]}))
    (policy / 'compatible.json').chmod(0o600)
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
def agent(root, binary, socket, *, guarded=True, hardened=False, private_tmp=False, prestart_override=None,
          extra_service=''):
    TRACKED.ZONE = PAIR.TARGET
    original = FIXTURE.configure
    def configure(*args, **kwargs):
        port, env = original(*args, **kwargs)
        with env.open('a') as output:
            output.write(f"T4PANEL_AGENT_ACCESS_GATE_ROOT='{root / 'gate'}'\n")
        return port, env
    script = Path(__file__).with_name('journal-import-start-guard.py').resolve()
    prestart = (f'/usr/bin/python3 {script} --agent {binary} --agent-user nobody '
                f'--policy {root / "policy" / "compatible.json"} --journal-root {root / "journal"} '
                f'--attestation-root {root / "attestation"}') if guarded else None
    if prestart_override is not None:
        if not guarded:
            raise ValueError('unguarded fixture cannot override its guard')
        prestart = prestart_override
    extra = (f'ProtectSystem=strict\nProtectHome=yes\nNoNewPrivileges=yes\n'
             f'PrivateTmp={"yes" if private_tmp else "no"}\n'
             f'ReadWritePaths={root / "journal"} {root / "sessions"}\n') if hardened else ''
    extra += extra_service
    with patch.object(FIXTURE, 'configure', side_effect=configure):
        with FIXTURE.agent(root, binary, socket, session_root=root / 'sessions', prestart=prestart,
                           service_extra=extra) as running:
            yield running


def reset(root, items):
    journal = root / 'journal'
    assert not (journal / ('.import-pending-' + BOT)).exists()
    for path in journal.glob(BOT + '.*.json'):
        path.unlink()
    FIXTURE.WRITES.populate(journal, items[0])


def changed_policy(root, digest, callback):
    policy = root / 'policy' / 'compatible.json'
    original = policy.read_bytes()
    policy.write_text(json.dumps({'schema': 1, 'compatibleSha256': sorted({digest, 'f' * 64})}))
    try:
        LIVE.denied(callback)
    finally:
        policy.write_bytes(original)


def reject_old_start(root, binary, socket):
    policy = root / 'policy' / 'compatible.json'
    original = policy.read_bytes()
    policy.write_text(json.dumps({'schema': 1, 'compatibleSha256': ['0' * 64]}))
    try:
        try:
            with agent(root, binary, socket):
                raise AssertionError('incompatible agent unexpectedly started')
        except subprocess.CalledProcessError:
            pass
    finally:
        policy.write_bytes(original)


def reboot_attestation(root, base, run_import):
    attestation = root / 'attestation'
    shutil.rmtree(attestation)
    LIVE.denied(run_import)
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
    assert run_import()['imported'] == 0
    LIVE.peer_write(base, '6' * 32)
