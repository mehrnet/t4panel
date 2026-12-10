#!/usr/bin/env python3
"""Disposable fixtures for the stopped test-bot backup rehearsal."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
from contextlib import contextmanager
from unittest.mock import patch

from t4panel_backup_agent_guard import AgentGuard
from t4panel_update_store import UpdateStore


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LIVE = load('stopped_live_fixture', 'test-live-recovery-systemd.py')
INBOX = load('stopped_inbox_fixture', 'test-live-recovery-inbox.py')
DB = load('stopped_database_fixture', 'test-backup-mariadb.py')
FIXTURE, TRACKED = LIVE.FIXTURE, LIVE.TRACKED
BOT, PEER = LIVE.BOT, LIVE.PEER
KEY = b'fixture-key-not-for-production!!' * 2


def command(args, **kwargs):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)


def prepare(root, binary):
    root.chmod(0o755)
    target = root / 'agent'
    shutil.copyfile(binary, target)
    target.chmod(0o755)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    FIXTURE.fences(root / 'fences')
    for name in ('life', 'worktrees', 'inbox'):
        (root / name).mkdir(mode=0o755)
    (root / 'snapshot').mkdir(mode=0o755)
    private = root / 'private'
    private.mkdir(mode=0o700)
    (root / 'backup-journal').mkdir(mode=0o700)
    key = private / 'key'
    key.write_bytes(KEY)
    key.chmod(0o600)
    tree = root / 'worktrees' / BOT
    tree.mkdir(mode=0o700)
    (tree / 'config.php').write_text('private fixture configuration\n')
    command(['git', 'init', '-q', str(tree)])
    command(['git', '-C', str(tree), 'add', 'config.php'])
    command(['git', '-C', str(tree), '-c', 'user.name=Fixture', '-c',
             'user.email=fixture@example.invalid', 'commit', '-qm', 'initial'])
    head = command(['git', '-C', str(tree), 'rev-parse', 'HEAD']).stdout
    (tree / 'config.php').write_text('modified private fixture\n')
    (tree / 'secret.txt').write_text('untracked private fixture\n')
    INBOX.setup_inbox(root)
    manager, readiness, _, _ = TRACKED.fixture.lifecycle.fixture(root / 'life')
    return target, digest, key, head, manager, readiness


@contextmanager
def agent_without_journal(root, binary, socket):
    original = FIXTURE.configure
    def configure(*args, **kwargs):
        port, env = original(*args, **kwargs)
        directory = root / 'registry'
        directory.mkdir(mode=0o750)
        group = pwd.getpwnam('nobody').pw_gid
        os.chown(directory, 0, group)
        registry = directory / 'databases.json'
        peer = {'botId': PEER, 'socket': str(socket), 'database': 'peer_test',
                'username': 'peer', 'password': 'fixture', 'writable': True}
        registry.write_text(json.dumps({'schema': 1, 'bindings': [binding(socket), peer]}))
        os.chown(registry, 0, group)
        registry.chmod(0o640)
        lines = env.read_text().splitlines(keepends=True)
        excluded = ('T4PANEL_AGENT_WRITE_JOURNAL=', 'T4PANEL_AGENT_DATABASES=', 'T4PANEL_AGENT_DATABASE_EDIT_BOTS=')
        env.write_text(''.join(line for line in lines if not line.startswith(excluded))
                       + f"T4PANEL_AGENT_DATABASE_REGISTRY='{registry}'\n"
                       + f"T4PANEL_AGENT_FILE_ROOT='{root / 'snapshot'}'\n"
                       + f"T4PANEL_AGENT_WORKTREE_PARENT='{root / 'worktrees'}'\n"
                       + "T4PANEL_AGENT_DYNAMIC_WORKTREES='1'\n")
        return port, env
    with patch.object(FIXTURE, 'configure', side_effect=configure):
        with FIXTURE.agent(root, binary, socket) as agent:
            yield agent


def guard(root, digest):
    return AgentGuard(FIXTURE.UNIT, digest, root / 'fences', FIXTURE.WRITES.UID,
                      registry=root / 'registry' / 'databases.json', worktrees=root / 'worktrees')


def binding(socket):
    return {'botId': BOT, 'socket': str(socket), 'database': 'fence_test',
            'username': 'fence', 'password': 'fixture', 'writable': True}


def restore(root, backup, key, target_socket, expected_head, operation):
    import t4panel_backup_bundle as bundle
    restored = root / 'restored'
    manifest = bundle.restore_bundle(BOT, backup / 'backup', key, restored)
    assert manifest['database'] == 'fence_test'
    tree = restored / 'tree'
    git = ['git', '-C', str(tree)]
    assert command(git + ['rev-parse', 'HEAD']).stdout == expected_head
    command(git + ['fsck', '--full'])
    assert (tree / 'config.php').read_text() == 'modified private fixture\n'
    assert (tree / 'secret.txt').read_text() == 'untracked private fixture\n'
    client = ['mariadb', '--no-defaults', f'--socket={target_socket}', '-uroot']
    command(client + ['-e', 'CREATE DATABASE fence_test CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci'])
    with (restored / 'database.sql').open('rb') as source:
        command(client + ['fence_test'], stdin=source)
    value = command(client + ['-N', '-e', 'SELECT value FROM fence_test.items WHERE id=1']).stdout.strip()
    assert value == b'initial'
    defaults = command(client + ['-N', '-e', "SELECT DEFAULT_COLLATION_NAME FROM information_schema.SCHEMATA "
                                  "WHERE SCHEMA_NAME='fence_test'"]).stdout.strip()
    assert defaults == b'utf8mb4_unicode_ci'
    from t4panel_update_intake import set_paused
    from t4panel_update_snapshot_auth import restore_authenticated
    life, inbox = root / 'target-life', root / 'target-inbox'
    life.mkdir(mode=0o755)
    inbox.mkdir(mode=0o700)
    manager, _, _, _ = TRACKED.fixture.lifecycle.fixture(life)
    manager.stop(BOT, timeout=0)
    set_paused(BOT, inbox, True)
    tag = json.loads((backup / 'set.json').read_bytes())['inboxTag']
    result = restore_authenticated(BOT, backup / 'inbox', inbox, manager, operation, KEY, tag)
    assert result['restored'] and result['total'] == 2
    store = UpdateStore(BOT, inbox)
    try:
        assert store.stats() == {'total': 2, 'queued': 1, 'leased': 1}
        assert [row['updateId'] for row in store.uncertain()] == [10]
    finally:
        store.close()
