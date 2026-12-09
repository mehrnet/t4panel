#!/usr/bin/env python3
"""Exercise prepared recovery workspaces in an isolated full restore."""
import importlib.util
import grp
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys

import t4panel_recovery_workspace as workspace
from t4panel_recovery_workspace_verify import verify_workspace


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


INBOX = load('workspace_inbox_fixture', 'test-live-recovery-inbox.py')
LIVE, PAIR = INBOX.LIVE, INBOX.PAIR
BOT, PEER = INBOX.BOT, INBOX.PEER


def command(args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def prepare_workspace_fixture(received, root, key, *, fault=lambda _stage: None):
    return workspace.prepare_workspace(received, root, BOT, PAIR.SOURCE, PAIR.TARGET,
                                       PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY, key, fault=fault)


def verify(received, prepared):
    return verify_workspace(prepared, received, BOT, PAIR.SOURCE, PAIR.TARGET,
                            PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)


def crash_preparation(received, root, key, boundary):
    parent = root / ('crash-' + boundary)
    parent.mkdir(mode=0o700)
    child = os.fork()
    if child == 0:
        def stop(stage):
            if stage == boundary:
                os._exit(73)
        try:
            prepare_workspace_fixture(received, parent, key, fault=stop)
        except BaseException:
            os._exit(74)
        os._exit(75)
    _, status = os.waitpid(child, 0)
    assert os.waitstatus_to_exitcode(status) == 73
    stage, final = (parent / name for name in workspace.names(BOT, PAIR.OPERATION))
    assert stage.is_dir()
    observed = workspace.inspect_workspace(received, parent, BOT, PAIR.SOURCE, PAIR.TARGET,
                                           PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    if boundary == 'after_publish':
        assert final.is_dir() and not list(stage.iterdir())
        assert observed['state'] == 'published-with-staging' and observed['verified']
        assert prepare_workspace_fixture(received, parent, key)['reused'] and verify(received, final)['verified']
    else:
        assert not final.exists()
        assert observed['state'] == ('staged' if boundary == 'ready_sealed' else 'interrupted')
        assert observed['verified'] == (boundary == 'ready_sealed')
        if boundary == 'ready_sealed':
            journal = stage / 'tree' / 'journal.json'
            original = journal.read_bytes()
            journal.write_bytes(original + b'changed')
            try:
                LIVE.denied(lambda: prepare_workspace_fixture(received, parent, key))
                assert not final.exists()
            finally:
                journal.write_bytes(original)
            assert prepare_workspace_fixture(received, parent, key)['resumed']
            assert not stage.exists() and verify(received, final)['verified']
        else:
            LIVE.denied(lambda: prepare_workspace_fixture(received, parent, key))


def tamper_checks(received, prepared):
    for path in (prepared / 'ready.json', prepared / 'journal.json',
                 prepared / 'inbox' / f'updates-{BOT}.sqlite3', prepared / 'restored' / 'database.sql',
                 prepared / 'restored' / 'tree' / 'config.php'):
        original = path.read_bytes()
        before = path.stat()
        path.write_bytes(original + b'changed')
        try:
            LIVE.denied(lambda: verify(received, prepared))
        finally:
            path.write_bytes(original)
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    extra = prepared / 'inbox' / 'unexpected'
    extra.touch()
    try:
        LIVE.denied(lambda: verify(received, prepared))
    finally:
        extra.unlink()
    assert verify(received, prepared)['verified']


def command_checks(received, root, key):
    parent = root / 'command-root'
    parent.mkdir(mode=0o700)
    base = [sys.executable, str(Path(__file__).with_name('transfer-recovery-pair.py'))]
    common = ['--bot-id', BOT, '--source', PAIR.SOURCE, '--target', PAIR.TARGET,
              '--epoch', str(PAIR.EPOCH), '--operation', PAIR.OPERATION, '--key-file', str(key),
              '--capture-dir', str(received), '--workspace-dir', str(parent)]
    result = json.loads(command(base + ['prepare-workspace'] + common).stdout)
    assert result['prepared'] and result['verified'] and not result['safeToActivate']
    assert json.loads(command(base + ['verify-workspace'] + common).stdout)['verified']
    inspected = json.loads(command(base + ['inspect-workspace'] + common).stdout)
    assert inspected['state'] == 'published' and inspected['verified']
    mapping = parent / 'identity.json'
    mapping.write_text(json.dumps({'schema': 1, 'users': {'0': pwd.getpwnam('nobody').pw_uid},
                                   'groups': {'0': grp.getgrnam('nogroup').gr_gid}}))
    mapping.chmod(0o600)
    planned = json.loads(command(base + ['plan-workspace-identities'] + common[:-2]
                                 + ['--mapping-file', str(mapping)]).stdout)
    assert planned['planned'] and not planned['metadataApplied'] and not planned['safeToActivate']


def prepare_checks(received, root, key):
    parent = root / 'prepared-root'
    parent.mkdir(mode=0o700)
    LIVE.denied(lambda: workspace.prepare_workspace(received, parent, BOT, PAIR.SOURCE, PAIR.TARGET,
                                                    PAIR.EPOCH + 1, PAIR.OPERATION, PAIR.KEY, key))
    result = prepare_workspace_fixture(received, parent, key)
    assert result['prepared'] and result['verified'] and not result['reused']
    assert not result['safeToActivate'] and not result['sqlImported'] and not result['telegramStateIncluded']
    assert result['filesystemMetadataRecorded'] and not result['metadataApplied']
    prepared = Path(result['path'])
    assert prepared.stat().st_uid == 0 and prepared.stat().st_mode & 0o777 == 0o700
    assert prepare_workspace_fixture(received, parent, key)['reused']
    LIVE.denied(lambda: verify_workspace(prepared, received, PEER, PAIR.SOURCE, PAIR.TARGET,
                                         PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY))
    command_checks(received, root, key)
    for boundary in ('stage_created', 'backup_restored', 'journal_copied', 'inbox_restored',
                     'ready_sealed', 'after_publish'):
        crash_preparation(received, root, key, boundary)
    tamper_checks(received, prepared)
    return prepared
