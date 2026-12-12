#!/usr/bin/env python3
"""Exercise target session-state application with a disposable systemd agent."""
import grp
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import time

from t4panel_scheduler_control import control_lock


def arguments(root, digest, paths, telegram, sessions, seals, gate, account, fixture, *, complete=False):
    pair, bot = fixture.PAIR, fixture.BOT
    action = 'apply-session-from-complete' if complete else 'apply-session-from-closed'
    location = ['--workspace-dir', str(root / 'closed-target')] if complete else ['--capture-dir', str(paths[3] / 'closed-set')]
    return [sys.executable, str(Path(__file__).with_name('transfer-recovery-pair.py')), action,
            '--bot-id', bot, '--source', pair.SOURCE, '--target', pair.TARGET, '--epoch', str(pair.EPOCH),
            '--operation', pair.OPERATION, '--key-file', str(paths[2]), *location,
            '--webhook-config-dir', str(telegram[1]), '--session-root', str(sessions), '--session-seals', str(seals),
            '--gate-root', str(gate), '--control-root', str(root / 'target-control'),
            '--agent-sha256', digest, '--agent-unit', fixture.FIXTURE.UNIT,
            '--agent-user', account.pw_name, '--agent-group', grp.getgrgid(account.pw_gid).gr_name]


def target_environment(original, root, sessions, gate, pair):
    target = original.replace(f"T4PANEL_AGENT_ZONE='{pair.SOURCE}'", f"T4PANEL_AGENT_ZONE='{pair.TARGET}'")
    target = target.replace(f"T4PANEL_AGENT_ACCESS_GATE_ROOT='{root / 'gate'}'", f"T4PANEL_AGENT_ACCESS_GATE_ROOT='{gate}'")
    target = target.replace(f"T4PANEL_AGENT_REVOCATION_ROOT='{root / 'sessions'}'", f"T4PANEL_AGENT_REVOCATION_ROOT='{sessions}'")
    assert target != original and f"T4PANEL_AGENT_ZONE='{pair.TARGET}'" in target
    return target


def peer_available(base, fixture):
    now = int(time.time())
    peer = fixture.TRACKED.worktrees.token(
        f'zone2:{fixture.PEER}:{fixture.PAIR.TARGET}:1:{now + 600}:{now + 28800}', fixture.TRACKED.KEY)
    assert fixture.TRACKED.worktrees.call(base, 'GET', f'/v1/read-access/{fixture.PEER}/files', peer)[0] == 204


def exercise(root, base, digest, paths, telegram, fixture):
    sessions, seals, gate = (root / name for name in ('target-sessions', 'target-session-seals', 'target-gate'))
    sessions.mkdir(mode=0o700)
    seals.mkdir(mode=0o700)
    gate.mkdir(mode=0o755)
    (root / 'target-control').mkdir(mode=0o755)
    account = pwd.getpwnam('nobody')
    os.chown(sessions, account.pw_uid, account.pw_gid)
    for bot in (fixture.BOT, fixture.PEER):
        fixture.SESSION_PROVISION.provision(sessions, bot, account.pw_uid, account.pw_gid, seals=seals)
    marker = gate / (fixture.BOT + '.denied')
    marker.touch(mode=0o644)
    marker.chmod(0o644)
    args = arguments(root, digest, paths, telegram, sessions, seals, gate, account, fixture)
    complete_args = arguments(root, digest, paths, telegram, sessions, seals, gate, account, fixture, complete=True)
    assert subprocess.run(args, capture_output=True, timeout=30).returncode != 0
    env = root / 'agent.env'
    original = env.read_text()
    try:
        env.write_text(target_environment(original, root, sessions, gate, fixture.PAIR))
        fixture.FIXTURE.command('restart', fixture.FIXTURE.UNIT)
        fixture.FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))
        with control_lock(fixture.BOT, root=root / 'target-control'):
            assert subprocess.run(complete_args, capture_output=True, timeout=30).returncode != 0
            peer_available(base, fixture)
        assert_applied(base, sessions, marker, args, complete_args, root, paths, fixture)
    finally:
        env.write_text(original)
        fixture.FIXTURE.command('restart', fixture.FIXTURE.UNIT)
        fixture.FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))


def assert_applied(base, sessions, marker, args, complete_args, root, paths, fixture):
    peer_before = (sessions / (fixture.PEER + '.cutoff')).read_bytes()
    state = sessions / (fixture.BOT + '.cutoff')
    package = root / 'closed-target' / f'complete-recovery-{fixture.BOT}-{fixture.PAIR.OPERATION}'
    session = package / 'session.json'
    original = session.read_bytes()
    session.write_bytes(original + b' ')
    try:
        assert subprocess.run(complete_args, capture_output=True, timeout=30).returncode != 0
        assert int(state.read_text().split()[0]) == 0
    finally:
        session.write_bytes(original)
    captured, hidden = paths[3] / 'closed-set', paths[3] / 'closed-set-hidden'
    captured.rename(hidden)
    try:
        result = json.loads(subprocess.run(complete_args, check=True, capture_output=True, timeout=30).stdout)
    finally:
        hidden.rename(captured)
    assert result['sessionStateApplied'] and result['changed'] and not result['safeToActivate']
    assert int(state.read_text().split()[0]) == 123
    assert not json.loads(subprocess.run(args, check=True, capture_output=True, timeout=30).stdout)['changed']
    assert (sessions / (fixture.PEER + '.cutoff')).read_bytes() == peer_before
    peer_available(base, fixture)
    marker.unlink()
    assert subprocess.run(args, capture_output=True, timeout=30).returncode != 0
    assert int(state.read_text().split()[0]) == 123
