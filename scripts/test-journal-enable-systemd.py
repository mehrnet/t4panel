#!/usr/bin/env python3
"""Rehearse first enablement with the exact installed test-zone agent."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


UPGRADE = load('journal_enable_upgrade', 'test-agent-upgrade-systemd.py')
PROVISION = load('journal_enable_provision', 'provision-write-journal.py')
FENCE = load('journal_enable_fence', 'provision-mutation-fence.py')
DATABASE = load('journal_enable_database', 'test_journal_enable_database.py')
DRIVER = load('journal_enable_driver', 'test_journal_enable_driver.py')
ROLLOUT = load('journal_rollout', 't4panel_journal_rollout.py')
EXPECTED = '4c9e7a9c3f277eb20162d1130c7d507e751661f28e4bfcbecf58eca38d8184ea'
REVISION = '428c1e4d7f8fd53afd2440fe57087f5f1d7a0f9c'
BOT, PEER = UPGRADE.BOT, UPGRADE.PEER


def env_file(root, fences):
    path = root / 'agent.env'
    lines = path.read_text().splitlines(keepends=True)
    journal = [line for line in lines if line.startswith('T4PANEL_AGENT_WRITE_JOURNAL=')]
    if len(journal) != 1:
        raise RuntimeError('invalid fixture journal environment')
    without = ''.join(line for line in lines if line not in journal)
    without += f"T4PANEL_AGENT_MUTATION_FENCE_ROOT='{fences}'\nT4PANEL_AGENT_MUTATION_FENCE_SEALS='1'\n"
    path.write_text(without); path.chmod(0o600)
    return path, without, without + journal[0]


def capability(base, available):
    code, body, _ = UPGRADE.call(base, 'GET', f'/v1/database/{BOT}/writes', UPGRADE.session(BOT))
    data = json.loads(body)
    assert code == 200 and data['available'] is available and data['cellAvailable'] is available
    assert UPGRADE.call(base, 'GET', f'/v1/database/{BOT}/writes', UPGRADE.session(PEER))[0] == 401


def run(binary):
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or os.getenv('container') != 'docker':
        raise RuntimeError('requires an isolated GitHub Actions systemd container')
    if hashlib.sha256(binary.read_bytes()).hexdigest() != EXPECTED:
        raise ValueError('incorrect installed-agent artifact')
    info = json.loads(UPGRADE.command(str(binary), '--build-info'))
    if info['revision'] != REVISION or info['target'] != 'x86_64-unknown-linux-musl':
        raise ValueError('incorrect installed-agent build information')
    if any(os.path.lexists(path) for path in (UPGRADE.UNIT_PATH, UPGRADE.PEER_PATH, UPGRADE.STATE_ROOT)):
        raise RuntimeError('fixture state already exists')
    with UPGRADE.isolated_identity(), tempfile.TemporaryDirectory(prefix='t4panel-enable-', dir='/opt') as name:
        root = Path(name); root.chmod(0o755)
        release = root / 'release'; release.mkdir(mode=0o755)
        shutil.copyfile(binary, release / 't4panel-agent'); (release / 't4panel-agent').chmod(0o755)
        database, socket, client = DATABASE.DATABASE.start_database(root)
        try:
            base = UPGRADE.configure(root)
            DATABASE.configure(root / 'agent.env', BOT, socket)
            fences = UPGRADE.STATE_ROOT / 'fences'
            for bot in (BOT, PEER):
                FENCE.provision(bot, root=fences, group=UPGRADE.USER, sealed=True)
            environment, without, enabled = env_file(root, fences)
            UPGRADE.PEER_PATH.write_text('[Service]\nType=simple\nExecStart=/bin/sleep infinity\n')
            UPGRADE.command('systemctl', 'daemon-reload'); UPGRADE.command('systemctl', 'start', UPGRADE.PEER_UNIT)
            peer_pid = UPGRADE.command('systemctl', 'show', UPGRADE.PEER_UNIT, '--property=MainPID', '--value')
            UPGRADE.switch(root, release); UPGRADE.ready(base, release); capability(base, False)
            assert UPGRADE.policy(base, save=True) == ['/private']
            DATABASE.drain(UPGRADE, base, fences, client)
            driver = DRIVER.Driver(UPGRADE, PROVISION, base, release, environment, without, enabled, fences, capability)
            assert ROLLOUT.activate(driver, check_only=True) == {'checked': True, 'activated': False}
            driver.fail = True
            try:
                ROLLOUT.activate(driver)
            except RuntimeError as error:
                assert str(error) == 'injected pre-exposure failure'
            else:
                raise AssertionError('injected rollout failure was accepted')
            assert driver.phases[-1] == 'baseline_restored'
            UPGRADE.command('systemctl', 'stop', UPGRADE.UNIT)
            (UPGRADE.STATE_ROOT / 'journal' / '.initialized').unlink()
            (UPGRADE.STATE_ROOT / 'journal' / '.agent.lock').unlink()
            UPGRADE.command('systemctl', 'start', UPGRADE.UNIT)
            driver.fail = False
            assert ROLLOUT.activate(driver) == {'checked': True, 'activated': True}
            DATABASE.tracked(UPGRADE, base, client, create=True)
            UPGRADE.switch(root, release); UPGRADE.ready(base, release); capability(base, True)
            assert UPGRADE.policy(base) == ['/private']
            DATABASE.tracked(UPGRADE, base, client)
            assert UPGRADE.command('systemctl', 'show', UPGRADE.PEER_UNIT, '--property=MainPID', '--value') == peer_pid
            assert without != enabled
        finally:
            subprocess.run(['systemctl', 'stop', UPGRADE.UNIT, UPGRADE.PEER_UNIT], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=False)
            UPGRADE.UNIT_PATH.unlink(missing_ok=True); UPGRADE.PEER_PATH.unlink(missing_ok=True)
            subprocess.run(['systemctl', 'daemon-reload'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            shutil.rmtree(UPGRADE.STATE_ROOT, ignore_errors=True)
            database.terminate(); database.wait(timeout=15)
    print('first journal enablement, drained mutations, persistent outcomes and peer isolation passed')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: test-journal-enable-systemd.py INSTALLED_AGENT')
    run(Path(sys.argv[1]))
