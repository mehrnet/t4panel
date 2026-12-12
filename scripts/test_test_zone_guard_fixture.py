#!/usr/bin/env python3
"""Synthetic host dependencies for the test-zone guarded upgrade driver."""
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import pwd
import subprocess
import time
from types import SimpleNamespace

from t4panel_live_agent_identity import AgentIdentity
from t4panel_live_recovery import open_fence
from t4panel_scheduler_control import control_lock
import test_live_journal_import_fixture as fixture
import t4panel_test_guard_upgrade_host as pilot


def fixtures(root):
    bots = (fixture.BOT, fixture.PEER)
    trees = root / 'trees'; trees.mkdir(mode=0o755)
    for bot in bots:
        (trees / bot).mkdir(mode=0o755)
    registry, roster, mapping = root / 'registry.json', root / 'roster.json', root / 'mapping.json'
    registry.write_text(json.dumps({'bindings': [{'botId': bot} for bot in bots]}))
    roster.write_text(json.dumps({'botIds': list(bots)}))
    mapping.write_text(json.dumps({'bots': {bot: 't4b' + bot for bot in bots}}))
    return trees, registry, roster, mapping


def module(root, base):
    trees, registry, roster, mapping = fixtures(root)
    guard = SimpleNamespace(BOT_IDS=(fixture.BOT, fixture.PEER), TREES=trees,
                            JOURNAL=root / 'journal', HASH=pilot.OLD)
    uid = pwd.getpwnam('nobody').pw_uid

    class EnabledAgent:
        def __init__(self, _identity, _sessions):
            self.identity = AgentIdentity(fixture.FIXTURE.UNIT, guard.HASH, root / 'journal', root / 'fences', uid,
                                          {'T4PANEL_AGENT_REVOCATION_ROOT': root / 'sessions'}, fixture.PAIR.TARGET)
            self.pid = self.identity.pid
            self.lock = os.open(root / 'journal' / '.agent.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            self.verify()

        def verify(self): self.identity.verify(self.lock)
        def close(self): os.close(self.lock)

    def capabilities(_shared, grants, available):
        for bot in guard.BOT_IDS:
            code, _body = fixture.TRACKED.call(base, 'GET', bot, '', grants[bot])
            assert code == 200 and available
        code, _body = fixture.TRACKED.call(base, 'GET', fixture.BOT, '', grants[fixture.PEER])
        assert code == 401

    guard.EnabledAgent, guard.capabilities = EnabledAgent, capabilities
    shared = SimpleNamespace(REGISTRY=registry, SERVICES=('peer',), SOCKETS=(), unit_active=lambda _unit: True)

    def command(*args):
        return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)

    def process_digest(unit):
        if unit == 't4panel-scheduler.service':
            return pilot.SCHEDULER
        pid = int(fixture.FIXTURE.command('show', fixture.FIXTURE.UNIT, '--property=MainPID', '--value').stdout)
        return digest(Path(f'/proc/{pid}/exe'))

    def wait_digest(unit, expected):
        for _ in range(150):
            try:
                if process_digest(unit) == expected:
                    return
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            time.sleep(0.1)
        raise RuntimeError('fixture agent did not start the expected executable')

    def tokens(_current):
        return {bot: fixture.TRACKED.grant(bot) for bot in guard.BOT_IDS}

    def probe(current, grants):
        for bot in guard.BOT_IDS:
            code, _body = fixture.TRACKED.call(base, 'GET', bot, '/history', grants[bot])
            assert code == 200
        current.verify()

    prior = SimpleNamespace(STATE=root / 'sessions', ROSTER=roster, process_digest=process_digest,
                            wait_digest=wait_digest,
                            command=command, tokens=tokens, probe=probe, enabled=lambda current: current.verify(),
                            main_pid=lambda _unit: os.getpid(), verify_shared=lambda pids: assert_pids(pids),
                            start_agent=lambda: fixture.FIXTURE.command('start', fixture.FIXTURE.UNIT))

    @contextmanager
    def hold():
        with ExitStack() as stack:
            for bot in sorted(guard.BOT_IDS):
                stack.enter_context(control_lock(bot, root=root / 'control'))
            for bot in sorted(guard.BOT_IDS):
                directory, lock = open_fence(root / 'fences', bot)
                stack.callback(os.close, directory); stack.callback(os.close, lock)
            yield

    def cutoffs(_prior):
        return {bot: tuple(map(int, (root / 'sessions' / (bot + '.cutoff')).read_text().split()))
                for bot in guard.BOT_IDS}

    old = SimpleNamespace(previous=prior, p=shared, agent_identity=None, hold=hold)
    return SimpleNamespace(Driver=lambda: old, guard=guard, cutoffs=cutoffs), mapping


def digest(path):
    import hashlib
    with path.open('rb') as binary:
        return hashlib.file_digest(binary, 'sha256').hexdigest()


def assert_pids(pids):
    assert pids == {'peer': os.getpid()}
