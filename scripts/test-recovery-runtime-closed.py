#!/usr/bin/env python3
"""Capture runtime-fenced database, inbox, session and closed Telegram state together."""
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

from t4panel_access_epoch import set_epoch
import t4panel_db_account_fence as dbfence
import t4panel_pilot_php_config as config
from t4panel_source_fence import prepare
import test_recovery_account_fence_support as database_fixture


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


CLOSED = load('runtime_closed_fixture', 'test-recovery-closed-capture.py')
RUNTIME = load('runtime_binding_fixture', 'test-live-recovery-runtime-binding.py')
COORD, LIVE, FIXTURE, TRACKED, PAIR = CLOSED.COORD, CLOSED.LIVE, CLOSED.FIXTURE, CLOSED.TRACKED, CLOSED.PAIR
BOT, PEER = CLOSED.BOT, CLOSED.PEER


def capture(manager, root, digest, paths, telegram, account_fence):
    tree, credentials, key, private = paths
    source, settings, service, _closure = telegram
    return CLOSED.closed.capture(manager, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION,
        key, root / 'journal', FIXTURE.WRITES.UID, tree, 'fence_test', credentials, private / 'runtime-closed',
        unit=FIXTURE.UNIT, expected_agent=digest, fences=root / 'fences', gate_root=root / 'gate',
        inbox_root=root / 'inbox', epoch_root=root / 'epochs', telegram_source=source,
        service_uid=service.pw_uid, service_gid=service.pw_gid, config_root=settings,
        session_root=root / 'sessions', session_seals=root / 'session-seals', account_fence=account_fence)


def held_capture(manager, root, base, digest, paths, telegram, account_fence):
    started, release, result = Event(), Event(), []
    original, writer = CLOSED.closed.capture_telegram, None
    def held(*args, **kwargs):
        started.set()
        if not release.wait(45):
            raise TimeoutError('closed runtime capture was not released')
        return original(*args, **kwargs)
    def task():
        try:
            result.append(capture(manager, root, digest, paths, telegram, account_fence))
        except Exception as error:
            result.append(error)
    with patch.object(CLOSED.closed, 'capture_telegram', side_effect=held):
        thread = Thread(target=task, daemon=True); thread.start()
        try:
            if not started.wait(60):
                if result and isinstance(result[0], Exception):
                    raise result[0]
                raise TimeoutError('closed runtime capture did not start')
            assert all(dbfence.account_state(account_fence['socket'], row['username'])
                       for row in account_fence['accounts'])
            writer = database_fixture.start_writer(account_fence)
            COORD.peer_write(base)
        finally:
            release.set(); thread.join(timeout=90)
            if writer is not None:
                try:
                    assert writer.wait(timeout=15) == 0
                finally:
                    if writer.poll() is None:
                        writer.kill(); writer.wait(timeout=10)
    assert not thread.is_alive() and len(result) == 1
    if isinstance(result[0], Exception):
        raise result[0]
    assert all(result[0][key] for key in ('runtimeConfigMatched', 'panelBindingVerified',
               'databaseTablesReadLocked', 'sessionStateIncluded', 'telegramStateIncluded'))
    assert not result[0]['sourceComplete'] and not result[0]['safeToActivate']


def prepare_target(root, paths, telegram, user):
    captured, key = paths[3] / 'runtime-closed', paths[2]
    assert CLOSED.verify(captured, *CLOSED.COMMON, CLOSED.TOKEN)['verified']
    target, mapping = root / 'target-workspace', paths[3] / 'identity-map.json'
    target.mkdir(mode=0o700)
    nobody = pwd.getpwnam('nobody')
    mapping.write_text(json.dumps({'schema': 1, 'users': {'0': nobody.pw_uid, str(user.pw_uid): user.pw_uid},
                                   'groups': {'0': nobody.pw_gid, str(user.pw_gid): user.pw_gid}}))
    mapping.chmod(0o600)
    parser = CLOSED.load('runtime_recovery_command', 'transfer-recovery-pair.py').argument_parser()
    args = parser.parse_args(['prepare-from-closed', '--bot-id', BOT, '--source', PAIR.SOURCE,
        '--target', PAIR.TARGET, '--epoch', str(PAIR.EPOCH), '--operation', PAIR.OPERATION,
        '--key-file', str(key), '--capture-dir', str(captured), '--webhook-config-dir', str(telegram[1]),
        '--mapping-file', str(mapping), '--workspace-dir', str(target)])
    import t4panel_recovery_workspace_command as command
    report = command.run(args, PAIR.KEY)
    assert report['telegramStateIncluded'] and report['sessionStateIncluded'] and not report['safeToActivate']


def setup(root, binary, user):
    copied = root / 'agent'; shutil.copyfile(binary, copied); copied.chmod(0o755)
    tools = root / 'tools'; tools.mkdir(mode=0o755)
    tokenizer = tools / 'tokenizer.php'; shutil.copyfile(config.TOKENIZER, tokenizer); tokenizer.chmod(0o644)
    config.TOKENIZER = tokenizer
    FIXTURE.WRITES.journal(root / 'journal'); FIXTURE.fences(root / 'fences')
    for name in ('gate', 'epochs', 'inbox', 'life', 'sessions', 'session-seals'):
        (root / name).mkdir(mode=0o700 if name.startswith('session') else 0o755)
    account = pwd.getpwnam('nobody')
    os.chown(root / 'sessions', account.pw_uid, account.pw_gid)
    for bot in (BOT, PEER):
        CLOSED.SESSION_PROVISION.provision(root / 'sessions', bot, account.pw_uid, account.pw_gid,
                                           seals=root / 'session-seals')
        set_epoch(bot, root / 'epochs', None, 1)
    CLOSED.INBOX.setup_inbox(root)
    return copied, hashlib.sha256(copied.read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    user = RUNTIME.user_create()
    try:
        TRACKED.ZONE = PAIR.SOURCE
        with tempfile.TemporaryDirectory(prefix='t4-runtime-closed-') as name:
            root = Path(name); root.chmod(0o755)
            binary, digest = setup(root, Path(sys.argv[1]).resolve(), user)
            manager, _routes, _runtime, _locks = TRACKED.fixture.lifecycle.fixture(root / 'life')
            database, socket, _client = TRACKED.fixture.start_database(root)
            try:
                paths = LIVE.inputs(root, socket)
                accounts = database_fixture.account_fixture(root, socket, BOT, registered_panel=True,
                                                            registered_runtime=True)
                accounts['registry'] = RUNTIME.REGISTRY.registry_file(root, socket, accounts['accounts'])
                parent, tree, _path, marker = RUNTIME.create_tree(root, user, accounts['accounts'])
                paths = (tree, *paths[1:])
                accounts['runtimeConfig'] = {'worktreeParent': parent, 'php': '/usr/bin/php'}
                with FIXTURE.agent(root, binary, socket, access_roots=True, session_root=root / 'sessions',
                                   database_registry=accounts['registry'], worktrees=parent) as (base, _pid):
                    manager.stop(BOT, timeout=0)
                    prepare(manager, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY,
                            root / 'gate', root / 'fences', root / 'inbox', root / 'epochs', 1)
                    telegram = CLOSED.setup_telegram(root, manager)
                    CLOSED.set_closure(manager, telegram[3])
                    held_capture(manager, root, base, digest, paths, telegram, accounts)
                    prepare_target(root, paths, telegram, user)
                    assert not marker.exists()
            finally:
                database.terminate(); database.wait(timeout=15)
    finally:
        subprocess.run(['/usr/sbin/userdel', user.pw_name], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print('runtime-fenced closed recovery and isolated target preparation passed')


if __name__ == '__main__':
    main()
