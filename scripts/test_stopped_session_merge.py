#!/usr/bin/env python3
"""Rehearse monotonic backup session merging with a fenced disposable agent."""
import grp
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import time

from t4panel_access_gate import change as change_gate
from t4panel_scheduler_control import control_lock
import t4panel_session_backup_format as wire
import t4panel_session_backup_merge as merge
import t4panel_stopped_backup_set as stopped


def make_backup(root, source, bot, operation, key, zone):
    destination = root / 'private' / 'session-merge-set'
    shutil.copytree(source, destination)
    receipt = json.loads((destination / 'set.json').read_bytes())
    (destination / 'session.json').write_bytes(wire.build(bot, zone, operation, stopped.session_key(key), 123, 456))
    (destination / 'set.json').write_bytes(stopped.make(destination, bot, operation, key, receipt['createdAt'],
        defaults=receipt['databaseDefaults'], base_table_count=receipt['baseTableCount'],
        journal_zone=zone, session_included=True, object_inventory=receipt.get('databaseObjects'),
        row_inventory=receipt.get('databaseRows')))
    return destination


def invoke(root, digest, backup, bot, operation, key, fixture, **hooks):
    account = pwd.getpwnam('nobody')
    return merge.merge(bot, fixture.PAIR.SOURCE, fixture.PAIR.TARGET, operation, key, backup,
        unit=fixture.FIXTURE.UNIT, expected_agent=digest, owner=account.pw_uid, group=account.pw_gid,
        session_root=root / 'sessions', session_seals=root / 'seals', gate_root=root / 'merge-gate',
        control_root=root / 'merge-control', **hooks)


def peer_available(base, fixture):
    now = int(time.time())
    token = fixture.TRACKED.worktrees.token(
        f'zone:{fixture.PEER}:{fixture.PAIR.TARGET}:{now + 600}:{now + 600}', fixture.TRACKED.KEY)
    assert fixture.TRACKED.worktrees.call(base, 'GET', f'/v1/read-access/{fixture.PEER}/files', token)[0] == 204


def command(root, digest, backup, bot, operation, key_path, fixture):
    account = pwd.getpwnam('nobody')
    args = [sys.executable, str(Path(__file__).with_name('merge-session-test-backup.py')),
        '--bot-id', bot, '--source-zone', fixture.PAIR.SOURCE, '--target-zone', fixture.PAIR.TARGET,
        '--operation', operation, '--key-file', str(key_path), '--backup', str(backup),
        '--agent-unit', fixture.FIXTURE.UNIT, '--agent-sha256', digest, '--agent-user', account.pw_name,
        '--agent-group', grp.getgrgid(account.pw_gid).gr_name, '--session-root', str(root / 'sessions'),
        '--session-seals', str(root / 'seals'), '--gate-root', str(root / 'merge-gate'),
        '--control-root', str(root / 'merge-control')]
    result = json.loads(subprocess.run(args, check=True, capture_output=True, timeout=30).stdout)
    assert result['sessionStateApplied'] and not result['changed'] and not result['safeToActivate']
    assert not result['backupFullyVerified'] and 'cutoff' not in result and 'latestIssued' not in result


def reject_preconditions(root, base, digest, backup, bot, operation, key, fixture):
    reject = fixture.LIVE.denied
    current = root / 'sessions' / (bot + '.cutoff')
    marker = root / 'merge-gate' / (bot + '.denied')
    original = current.read_bytes()
    reject(lambda: invoke(root, digest, backup, fixture.PEER, operation, key, fixture))
    reject(lambda: invoke(root, '0' * 64, backup, bot, operation, key, fixture))
    reject(lambda: invoke(root, digest, backup, bot, operation, b'x' * 32, fixture))
    session = backup / 'session.json'
    saved = session.read_bytes()
    session.write_bytes(saved + b' ')
    try:
        reject(lambda: invoke(root, digest, backup, bot, operation, key, fixture))
    finally:
        session.write_bytes(saved)
    marker.unlink()
    try:
        reject(lambda: invoke(root, digest, backup, bot, operation, key, fixture))
    finally:
        marker.touch(mode=0o644); marker.chmod(0o644)
    with control_lock(bot, root=root / 'merge-control'):
        reject(lambda: invoke(root, digest, backup, bot, operation, key, fixture))
        reject(lambda: change_gate(bot, root / 'merge-gate', False, control_root=root / 'merge-control'))
    peer_available(base, fixture)
    assert current.read_bytes() == original


def merge_checks(root, base, digest, backup, bot, operation, key_path, key, fixture):
    current = root / 'sessions' / (bot + '.cutoff')
    marker = root / 'merge-gate' / (bot + '.denied')
    reject = fixture.LIVE.denied
    def lose_gate():
        marker.unlink()
    try:
        reject(lambda: invoke(root, digest, backup, bot, operation, key, fixture, before_publish=lose_gate))
        assert current.read_bytes() == b'0 10\n'
    finally:
        marker.touch(mode=0o644); marker.chmod(0o644)
    def restart_agent():
        fixture.FIXTURE.command('restart', fixture.FIXTURE.UNIT)
        fixture.FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))
    reject(lambda: invoke(root, digest, backup, bot, operation, key, fixture, before_publish=restart_agent))
    assert current.read_bytes() == b'0 10\n'
    replace_lock(root, digest, backup, bot, operation, key, fixture)
    replace_backup(root, digest, backup, bot, operation, key, fixture)
    assert current.read_bytes() == b'0 10\n'
    def interrupted():
        raise RuntimeError('synthetic interruption after publication')
    reject(lambda: invoke(root, digest, backup, bot, operation, key, fixture, after_publish=interrupted))
    assert current.read_bytes() == b'123 456\n'
    result = invoke(root, digest, backup, bot, operation, key, fixture)
    assert result['sessionStateApplied'] and not result['changed'] and not result['safeToActivate']
    current.write_text('200 900\n')
    assert not invoke(root, digest, backup, bot, operation, key, fixture)['changed']
    assert current.read_bytes() == b'200 900\n'
    command(root, digest, backup, bot, operation, key_path, fixture)
    peer_available(base, fixture)


def replace_lock(root, digest, backup, bot, operation, key, fixture):
    path = root / 'sessions' / (bot + '.lock')
    previous = root / 'sessions' / (bot + '.previous')
    def replace():
        info = path.stat()
        path.rename(previous)
        path.touch(mode=0o600)
        os.chown(path, info.st_uid, info.st_gid)
    try:
        fixture.LIVE.denied(lambda: invoke(root, digest, backup, bot, operation, key, fixture,
                                           before_publish=replace))
    finally:
        if previous.exists():
            path.unlink(missing_ok=True)
            previous.rename(path)


def replace_backup(root, digest, backup, bot, operation, key, fixture):
    path = backup / 'session.json'
    original = path.read_bytes()
    try:
        fixture.LIVE.denied(lambda: invoke(root, digest, backup, bot, operation, key, fixture,
                                           before_publish=lambda: path.write_bytes(original + b' ')))
    finally:
        path.write_bytes(original)


def exercise(root, base, digest, source, bot, key_path, fixture):
    operation, key = '1' * 32, fixture.KEY
    backup = make_backup(root, source, bot, operation, key, fixture.PAIR.SOURCE)
    gate, control = root / 'merge-gate', root / 'merge-control'
    gate.mkdir(mode=0o755); control.mkdir(mode=0o755)
    marker = gate / (bot + '.denied')
    marker.touch(mode=0o644); marker.chmod(0o644)
    env = root / 'agent.env'
    original_env = env.read_text()
    target = original_env.replace(f"T4PANEL_AGENT_ZONE='{fixture.PAIR.SOURCE}'",
                                  f"T4PANEL_AGENT_ZONE='{fixture.PAIR.TARGET}'")
    target += f"T4PANEL_AGENT_ACCESS_GATE_ROOT='{gate}'\n"
    current = root / 'sessions' / (bot + '.cutoff')
    original_state = current.read_bytes()
    peer = root / 'sessions' / (fixture.PEER + '.cutoff')
    peer_before = peer.read_bytes()
    try:
        current.write_text('0 10\n')
        env.write_text(target)
        fixture.FIXTURE.command('restart', fixture.FIXTURE.UNIT)
        fixture.FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))
        reject_preconditions(root, base, digest, backup, bot, operation, key, fixture)
        merge_checks(root, base, digest, backup, bot, operation, key_path, key, fixture)
        assert peer.read_bytes() == peer_before
    finally:
        env.write_text(original_env)
        current.write_bytes(original_state)
        fixture.FIXTURE.command('restart', fixture.FIXTURE.UNIT)
        fixture.FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))
