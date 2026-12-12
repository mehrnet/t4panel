#!/usr/bin/env python3
"""Rehearse locked bot and Telegram capture with a disposable agent and database."""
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
from types import SimpleNamespace
from unittest.mock import patch

import t4panel_recovery_closed_capture as closed
from t4panel_recovery_closed_verify import verify
from t4panel_access_epoch import set_epoch
from t4panel_access_gate import change as change_gate
from t4panel_source_fence import prepare
from t4panel_update_intake import set_paused
import t4panel_webhook_config as config
import t4panel_webhook_handoff as handoff


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


INBOX = load('closed_inbox_fixture', 'test-live-recovery-inbox.py')
SESSION_PROVISION = load('closed_session_provision', 'provision-session-revocation.py')
SESSION_APPLY = load('closed_session_apply', 'test_recovery_session_apply.py')
SESSION_PACKAGE = load('closed_session_package', 'test_recovery_session_package.py')
COORD, LIVE, FIXTURE, TRACKED, PAIR = INBOX.COORD, INBOX.LIVE, INBOX.FIXTURE, INBOX.TRACKED, INBOX.PAIR
BOT, PEER = INBOX.BOT, INBOX.PEER
TOKEN = BOT + ':' + 'A' * 24
COMMON = (BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)


def setup_telegram(root, manager):
    source, settings = root / 'telegram-source', root / 'telegram-settings'
    source.mkdir(mode=0o700)
    settings.mkdir(mode=0o700)
    service = pwd.getpwnam('nobody')
    os.chown(source, service.pw_uid, service.pw_gid)
    tree = source / TOKEN
    tree.mkdir(mode=0o700)
    os.chown(tree, service.pw_uid, service.pw_gid)
    data = tree / 'td.binlog'
    data.write_bytes(b'synthetic closed Telegram state')
    data.chmod(0o600)
    os.chown(data, service.pw_uid, service.pw_gid)
    document = {'schema': 1, 'botId': BOT, 'token': TOKEN, 'target': 'http://127.0.0.1:8080/bot',
                'apiHost': '127.0.0.1', 'apiPort': 48081}
    path = settings / (BOT + '.json')
    path.write_text(json.dumps(document))
    path.chmod(0o600)
    client, target, secret, updates = config.load(BOT, root=settings)
    tag = handoff.config_tag(client, target, secret, updates)
    prior = {'schema': 1, 'botId': BOT, 'action': 'withdraw', 'phase': 'confirmed',
             'operationId': 'a' * 32, 'configTag': tag}
    journal = manager.state_root / ('webhook-' + BOT + '.json')
    journal.write_text(json.dumps(prior))
    journal.chmod(0o600)
    closure = {'schema': 1, 'botId': BOT, 'operationId': PAIR.OPERATION, 'epoch': PAIR.EPOCH,
               'configTag': tag, 'phase': 'closed', 'retryAt': 0}
    return source, settings, service, closure


def set_closure(manager, closure):
    path = manager.state_root / ('telegram-close-' + BOT + '.json')
    path.write_text(json.dumps(closure))
    path.chmod(0o600)
    return path


def take(manager, root, digest, paths, telegram, name):
    tree, credentials, key, private = paths
    source, settings, service, _closure = telegram
    return closed.capture(manager, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION,
        key, root / 'journal', FIXTURE.WRITES.UID, tree, 'fence_test', credentials, private / name,
        unit=FIXTURE.UNIT, expected_agent=digest, fences=root / 'fences', gate_root=root / 'gate',
        inbox_root=root / 'inbox', epoch_root=root / 'epochs', telegram_source=source,
        service_uid=service.pw_uid, service_gid=service.pw_gid, config_root=settings,
        session_root=root / 'sessions', session_seals=root / 'session-seals')


def held_capture(manager, root, base, digest, paths, telegram):
    entered, release, result = Event(), Event(), []
    original = closed.capture_telegram
    def held(*args, **kwargs):
        entered.set()
        if not release.wait(20):
            raise TimeoutError('Telegram capture was not released')
        return original(*args, **kwargs)
    def task():
        try:
            result.append(take(manager, root, digest, paths, telegram, 'closed-set'))
        except Exception as error:
            result.append(error)
    with patch.object(closed, 'capture_telegram', side_effect=held):
        thread = Thread(target=task, daemon=True)
        thread.start()
        try:
            if not entered.wait(25):
                if result and isinstance(result[0], Exception):
                    raise result[0]
                raise AssertionError('closed capture did not start')
            LIVE.denied(lambda: manager.start(BOT, timeout=0))
            LIVE.denied(lambda: set_paused(BOT, root / 'inbox', False))
            LIVE.denied(lambda: change_gate(BOT, root / 'gate', False, control_root=manager.state_root))
            COORD.reject_shared_lock(root / 'inbox' / f'dispatch-{BOT}.lock')
            COORD.peer_write(base)
        finally:
            release.set()
            thread.join(timeout=45)
    assert not thread.is_alive() and len(result) == 1
    if isinstance(result[0], Exception):
        raise result[0]
    assert result[0]['captured'] and result[0]['telegramStateIncluded']
    assert result[0]['localFencesHeldDuringCapture'] and not result[0]['sourceComplete']
    assert not result[0]['safeToActivate']


def commands(paths, telegram, root, *, captured=None):
    import t4panel_recovery_workspace_command as workspace_command
    source, settings, service, _closure = telegram
    del source
    captured, key = captured or paths[3] / 'closed-set', paths[2]
    base = [sys.executable, str(Path(__file__).with_name('transfer-recovery-pair.py'))]
    common = ['--bot-id', BOT, '--source', PAIR.SOURCE, '--target', PAIR.TARGET,
              '--epoch', str(PAIR.EPOCH), '--operation', PAIR.OPERATION, '--key-file', str(key),
              '--capture-dir', str(captured), '--webhook-config-dir', str(settings)]
    result = subprocess.run(base + ['verify-coordinated-complete'] + common, check=True, capture_output=True)
    assert json.loads(result.stdout)['verified']
    workspace = root / 'closed-target'
    workspace.mkdir(mode=0o700)
    mapping = workspace / 'closed-mapping.json'
    mapping.write_text(json.dumps({'schema': 1, 'users': {'0': service.pw_uid},
                                   'groups': {'0': service.pw_gid}}))
    mapping.chmod(0o600)
    parser = load('recovery_command', 'transfer-recovery-pair.py').argument_parser()
    parsed = parser.parse_args(['prepare-from-closed'] + common +
        ['--mapping-file', str(mapping), '--workspace-dir', str(workspace)])
    report = workspace_command.run(parsed, PAIR.KEY)
    assert report['telegramStateIncluded'] and report['sessionStateIncluded']
    result = subprocess.run(base + ['prepare-from-closed'] + common +
        ['--mapping-file', str(mapping), '--workspace-dir', str(workspace)], check=True, capture_output=True)
    value = json.loads(result.stdout)
    assert value['telegramStateIncluded'] and value['sessionStateIncluded']
    fixture = SimpleNamespace(BOT=BOT, PAIR=PAIR, COMMON=COMMON, TOKEN=TOKEN, LIVE=LIVE)
    SESSION_PACKAGE.exercise(captured, workspace, mapping, key, fixture)
    return Path(value['path'])


def exercise(manager, root, base, digest, paths):
    telegram = setup_telegram(root, manager)
    LIVE.denied(lambda: take(manager, root, digest, paths, telegram, 'no-closure'))
    assert not (paths[3] / 'no-closure').exists()
    closure = set_closure(manager, telegram[3])
    held_capture(manager, root, base, digest, paths, telegram)
    captured = paths[3] / 'closed-set'
    report = verify(captured, *COMMON, TOKEN)
    assert report['verified'] and report['sessionStateIncluded']
    session = json.loads((captured / 'session.json').read_text())
    assert (session['cutoff'], session['latestIssued']) == (123, 456)
    session_file = captured / 'session.json'
    original_session = session_file.read_bytes()
    session_file.write_bytes(original_session + b' ')
    try:
        LIVE.denied(lambda: verify(captured, *COMMON, TOKEN))
    finally:
        session_file.write_bytes(original_session)
    LIVE.denied(lambda: verify(captured, *COMMON[:-1], b'x' * 32, TOKEN))
    saved = closure.read_bytes()
    changed = dict(telegram[3], epoch=PAIR.EPOCH + 1)
    set_closure(manager, changed)
    try:
        LIVE.denied(lambda: take(manager, root, digest, paths, telegram, 'wrong-closure'))
        assert not (paths[3] / 'wrong-closure').exists()
    finally:
        closure.write_bytes(saved)
    original = closed.capture_telegram
    def interrupt_closure(*args, **kwargs):
        result = original(*args, **kwargs)
        set_closure(manager, changed)
        return result
    try:
        with patch.object(closed, 'capture_telegram', side_effect=interrupt_closure):
            LIVE.denied(lambda: take(manager, root, digest, paths, telegram, 'changed-closure'))
        assert not (paths[3] / 'changed-closure').exists()
    finally:
        closure.write_bytes(saved)
    commands(paths, telegram, root)
    return telegram


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    TRACKED.ZONE = PAIR.SOURCE
    with tempfile.TemporaryDirectory(prefix='t4-closed-recovery-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        FIXTURE.WRITES.journal(root / 'journal')
        FIXTURE.fences(root / 'fences')
        for directory in ('gate', 'epochs', 'inbox', 'life'):
            (root / directory).mkdir(mode=0o755)
        sessions, seals = root / 'sessions', root / 'session-seals'
        sessions.mkdir(mode=0o700)
        seals.mkdir(mode=0o700)
        account = pwd.getpwnam('nobody')
        os.chown(sessions, account.pw_uid, account.pw_gid)
        for bot in (BOT, PEER):
            SESSION_PROVISION.provision(sessions, bot, account.pw_uid, account.pw_gid, seals=seals)
        (sessions / (BOT + '.cutoff')).write_text('123 456\n')
        for bot in (BOT, PEER):
            set_epoch(bot, root / 'epochs', None, 1)
        INBOX.setup_inbox(root)
        manager, _routes, _runtime, _locks = TRACKED.fixture.lifecycle.fixture(root / 'life')
        database, socket, _client = TRACKED.fixture.start_database(root)
        try:
            paths = LIVE.inputs(root, socket)
            with FIXTURE.agent(root, binary, socket, access_roots=True, session_root=sessions) as (base, pid):
                manager.stop(BOT, timeout=0)
                prepare(manager, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY,
                        root / 'gate', root / 'fences', root / 'inbox', root / 'epochs', 1)
                telegram = exercise(manager, root, base, digest, paths)
                assert int(FIXTURE.command('show', FIXTURE.UNIT, '--property=MainPID', '--value').stdout) == pid
                SESSION_APPLY.exercise(root, base, digest, paths, telegram, sys.modules[__name__])
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('coordinated recovery and recorded-closed Telegram snapshot kept peer and locks intact')


if __name__ == '__main__':
    main()
