#!/usr/bin/env python3
"""Rehearse first enablement with the exact installed test-zone agent."""
import fcntl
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


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


UPGRADE = load('journal_enable_upgrade', 'test-agent-upgrade-systemd.py')
PROVISION = load('journal_enable_provision', 'provision-write-journal.py')
FENCE = load('journal_enable_fence', 'provision-mutation-fence.py')
DATABASE = load('journal_enable_database', 'test_journal_enable_database.py')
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


def held_enable(root, base, release, environment, without, enabled, fences):
    held = []
    try:
        for bot in (BOT, PEER):
            fd = os.open(fences / (bot + '.lock'), os.O_RDONLY | os.O_NOFOLLOW)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); held.append(fd)
        UPGRADE.command('systemctl', 'stop', UPGRADE.UNIT)
        journal = UPGRADE.STATE_ROOT / 'journal'
        (journal / '.initialized').unlink()
        account = pwd.getpwnam(UPGRADE.USER)
        PROVISION.initialize(journal, account.pw_uid, account.pw_gid)
        environment.write_text(enabled); environment.chmod(0o600)
        UPGRADE.command('systemctl', 'start', UPGRADE.UNIT)
        UPGRADE.ready(base, release); capability(base, True)
        request = {'operationId': 'a' * 32, 'sql': 'UPDATE items SET value=1', 'confirmWrite': True}
        code, _body, _headers = UPGRADE.call(base, 'POST', f'/v1/database/{BOT}/writes', UPGRADE.session(BOT), request)
        assert code == 503
        assert not any(item.name.startswith(BOT + '.') for item in journal.iterdir())
        UPGRADE.command('systemctl', 'stop', UPGRADE.UNIT)
        environment.write_text(without); environment.chmod(0o600)
        UPGRADE.command('systemctl', 'start', UPGRADE.UNIT)
        UPGRADE.ready(base, release); capability(base, False)
        UPGRADE.command('systemctl', 'stop', UPGRADE.UNIT)
        environment.write_text(enabled); environment.chmod(0o600)
        UPGRADE.command('systemctl', 'start', UPGRADE.UNIT)
        UPGRADE.ready(base, release); capability(base, True)
    finally:
        for fd in reversed(held):
            os.close(fd)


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
            held_enable(root, base, release, environment, without, enabled, fences)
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
