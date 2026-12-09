#!/usr/bin/env python3
"""Exercise authenticated identity mapping inside a disposable full restore."""
import grp
import json
import os
from pathlib import Path
import pwd
import sys

import t4panel_recovery_identity_stage as stage
from t4panel_recovery_identity_verify import verify
import test_recovery_workspace_fixture as fixture

BOT, PAIR = fixture.BOT, fixture.PAIR


def mapping_file(parent):
    path = parent / 'identity.json'
    path.write_text(json.dumps({'schema': 1, 'users': {'0': pwd.getpwnam('nobody').pw_uid},
                                'groups': {'0': grp.getgrnam('nogroup').gr_gid}}))
    path.chmod(0o600)
    return path


def prepare(received, parent, key, mapping, *, fault=lambda _stage: None):
    return stage.prepare(received, parent, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH,
                         PAIR.OPERATION, PAIR.KEY, key, mapping, fault=fault)


def inspect(received, mapped):
    return verify(mapped, received, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)


def crash(received, root, key, boundary):
    parent = root / ('mapping-crash-' + boundary)
    parent.mkdir(mode=0o700)
    mapping = mapping_file(parent)
    pid = os.fork()
    if pid == 0:
        def stop(point):
            if point == boundary:
                os._exit(73)
        try:
            prepare(received, parent, key, mapping, fault=stop)
        except BaseException:
            os._exit(74)
        os._exit(75)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 73
    partial, final = (parent / name for name in stage.names(BOT, PAIR.OPERATION))
    assert partial.is_dir()
    observed = stage.inspect(received, parent, BOT, PAIR.SOURCE, PAIR.TARGET,
                             PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)
    if boundary == 'after_publish':
        assert final.is_dir() and not list(partial.iterdir())
        assert observed['state'] == 'published-with-staging' and observed['verified']
        assert prepare(received, parent, key, mapping)['reused'] and inspect(received, final)['verified']
    elif boundary == 'ready_sealed':
        assert not final.exists()
        assert observed['state'] == 'staged' and observed['verified']
        document = partial / 'tree' / 'mapping.json'
        original = document.read_bytes()
        document.write_bytes(original + b'changed')
        try:
            fixture.LIVE.denied(lambda: prepare(received, parent, key, mapping))
            assert not final.exists()
        finally:
            document.write_bytes(original)
        assert prepare(received, parent, key, mapping)['resumed']
        assert not partial.exists() and inspect(received, final)['verified']
    else:
        assert not final.exists()
        assert observed['state'] == 'interrupted' and not observed['verified']
        fixture.LIVE.denied(lambda: prepare(received, parent, key, mapping))


def command_checks(received, root, key):
    parent = root / 'mapped-command'
    parent.mkdir(mode=0o700)
    mapping = mapping_file(parent)
    base = [sys.executable, str(Path(__file__).with_name('transfer-recovery-pair.py'))]
    common = ['--bot-id', BOT, '--source', PAIR.SOURCE, '--target', PAIR.TARGET,
              '--epoch', str(PAIR.EPOCH), '--operation', PAIR.OPERATION, '--key-file', str(key),
              '--capture-dir', str(received), '--workspace-dir', str(parent)]
    result = json.loads(fixture.command(base + ['prepare-mapped-workspace'] + common
                                        + ['--mapping-file', str(mapping)]).stdout)
    assert result['prepared'] and result['metadataApplied'] and not result['safeToActivate']
    assert json.loads(fixture.command(base + ['verify-mapped-workspace'] + common).stdout)['verified']
    assert json.loads(fixture.command(base + ['inspect-mapped-workspace'] + common).stdout)['state'] == 'published'


def mapped_checks(received, root, key):
    parent = root / 'mapped-root'
    parent.mkdir(mode=0o700)
    mapping = mapping_file(parent)
    result = prepare(received, parent, key, mapping)
    assert result['prepared'] and result['metadataApplied'] and result['inboxIncluded'] and result['journalIncluded']
    assert not result['safeToActivate']
    mapped = Path(result['path'])
    tree = mapped / 'tree'
    assert tree.stat().st_uid == pwd.getpwnam('nobody').pw_uid
    assert (tree / 'config.php').stat().st_uid == pwd.getpwnam('nobody').pw_uid
    assert prepare(received, parent, key, mapping)['reused']
    untrusted = parent / stage.names(BOT, PAIR.OPERATION)[0]
    untrusted.mkdir(mode=0o755)
    untrusted.chmod(0o755)
    try:
        fixture.LIVE.denied(lambda: prepare(received, parent, key, mapping))
    finally:
        untrusted.rmdir()
    original = mapping.read_bytes()
    mapping.write_text(json.dumps({'schema': 1, 'users': {'0': pwd.getpwnam('daemon').pw_uid},
                                   'groups': {'0': grp.getgrnam('daemon').gr_gid}}))
    try:
        fixture.LIVE.denied(lambda: prepare(received, parent, key, mapping))
    finally:
        mapping.write_bytes(original)
    target = tree / 'config.php'
    before = target.stat()
    os.chown(target, 0, -1)
    try:
        fixture.LIVE.denied(lambda: inspect(received, mapped))
    finally:
        os.chown(target, before.st_uid, -1)
    assert inspect(received, mapped)['verified']
    sql = mapped / 'database.sql'
    sql.chmod(0o644)
    try:
        fixture.LIVE.denied(lambda: inspect(received, mapped))
    finally:
        sql.chmod(0o600)
    assert inspect(received, mapped)['verified']
    for path in (mapped / 'journal.json', mapped / 'inbox' / f'updates-{BOT}.sqlite3'):
        original = path.read_bytes()
        path.write_bytes(original + b'changed')
        try:
            fixture.LIVE.denied(lambda: inspect(received, mapped))
        finally:
            path.write_bytes(original)
    assert inspect(received, mapped)['verified']
    for boundary in ('stage_created', 'backup_restored', 'metadata_applied', 'inbox_restored',
                     'ready_sealed', 'after_publish'):
        crash(received, root, key, boundary)
    command_checks(received, root, key)
    return mapped
