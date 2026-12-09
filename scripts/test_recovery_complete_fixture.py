#!/usr/bin/env python3
"""Exercise a self-contained recovery package on an isolated runner."""
import json
import os
from pathlib import Path
import pwd
import sys

import t4panel_recovery_complete as complete
from t4panel_recovery_complete_verify import verify
from t4panel_telegram_state_snapshot import capture, restore_staged
import test_recovery_workspace_fixture as fixture
from test_recovery_mapped_fixture import mapping_file

BOT, PAIR = fixture.BOT, fixture.PAIR
TOKEN = BOT + ':' + 'A' * 24
COMMON = (BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY)


def telegram_fixture(root):
    service = pwd.getpwnam('nobody')
    source, archives = root / 'telegram-source', root / 'telegram-archives'
    source.mkdir(mode=0o700)
    archives.mkdir(mode=0o700)
    os.chown(source, service.pw_uid, service.pw_gid)
    tree = source / TOKEN
    tree.mkdir(mode=0o700)
    os.chown(tree, service.pw_uid, service.pw_gid)
    state = tree / 'td.binlog'
    state.write_bytes(b'synthetic closed Telegram state')
    state.chmod(0o600)
    os.chown(state, service.pw_uid, service.pw_gid)
    result = capture(BOT, TOKEN, PAIR.OPERATION, PAIR.KEY, source, archives,
                     service_uid=service.pw_uid, service_gid=service.pw_gid)
    return archives / f'telegram-state-{BOT}-{PAIR.OPERATION}.tar.gz', result['tag']


def prepare(received, parent, key, mapping, archive, tag, *, fault=lambda _stage: None):
    return complete.prepare(received, parent, *COMMON, key, mapping, archive, tag, TOKEN, fault=fault)


def interruption(received, root, key, archive, tag, boundary):
    parent = root / ('complete-crash-' + boundary)
    parent.mkdir(mode=0o700)
    mapping = mapping_file(parent)
    pid = os.fork()
    if pid == 0:
        def stop(point):
            if point == boundary:
                os._exit(73)
        try:
            prepare(received, parent, key, mapping, archive, tag, fault=stop)
        except BaseException:
            os._exit(74)
        os._exit(75)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 73
    stage, final = (parent / name for name in complete.names(BOT, PAIR.OPERATION))
    observed = complete.inspect(parent, *COMMON, TOKEN)
    if boundary == 'after_publish':
        assert final.is_dir() and not list(stage.iterdir())
        assert observed['verified'] and observed['state'] == 'published-with-staging'
        assert prepare(received, parent, key, mapping, archive, tag)['reused']
    elif boundary == 'ready_sealed':
        assert not final.exists()
        assert observed['verified'] and observed['state'] == 'staged'
        assert prepare(received, parent, key, mapping, archive, tag)['resumed']
        assert not stage.exists()
    else:
        assert stage.is_dir() and not final.exists()
        assert not observed['verified'] and observed['state'] == 'interrupted'
        fixture.LIVE.denied(lambda: prepare(received, parent, key, mapping, archive, tag))


def command_checks(received, root, key, archive, tag):
    parent, config = root / 'complete-command', root / 'complete-config'
    parent.mkdir(mode=0o700)
    config.mkdir(mode=0o700)
    mapping = mapping_file(parent)
    settings = {'schema': 1, 'botId': BOT, 'token': TOKEN, 'target': 'http://127.0.0.1:8080/bot',
                'apiHost': '127.0.0.1', 'apiPort': 48081}
    path = config / (BOT + '.json')
    path.write_text(json.dumps(settings))
    path.chmod(0o600)
    base = [sys.executable, str(Path(__file__).with_name('transfer-recovery-pair.py'))]
    common = ['--bot-id', BOT, '--source', PAIR.SOURCE, '--target', PAIR.TARGET,
              '--epoch', str(PAIR.EPOCH), '--operation', PAIR.OPERATION, '--key-file', str(key),
              '--workspace-dir', str(parent), '--webhook-config-dir', str(config)]
    result = json.loads(fixture.command(base + ['prepare-complete-workspace'] + common +
        ['--capture-dir', str(received), '--mapping-file', str(mapping), '--telegram-archive', str(archive),
         '--telegram-tag', tag]).stdout)
    assert result['prepared'] and result['telegramStateIncluded'] and not result['safeToActivate']
    assert json.loads(fixture.command(base + ['verify-complete-workspace'] + common).stdout)['verified']
    assert json.loads(fixture.command(base + ['inspect-complete-workspace'] + common).stdout)['state'] == 'published'


def reject_changes(package, received, parent, key, mapping, archive, tag):
    fixture.LIVE.denied(lambda: verify(package, *COMMON[:-1], b'x' * 32, TOKEN))
    fixture.LIVE.denied(lambda: verify(package, *COMMON, BOT + ':' + 'B' * 24))
    wrong_epoch = (*COMMON[:3], PAIR.EPOCH + 1, *COMMON[4:])
    fixture.LIVE.denied(lambda: verify(package, *wrong_epoch, TOKEN))
    for path in (package / 'complete.json', package / 'source' / 'recovery' / 'backup' / 'backup.tar.gz',
                 package / 'telegram' / archive.name):
        original = path.read_bytes()
        path.write_bytes(original + b'changed')
        try:
            fixture.LIVE.denied(lambda: verify(package, *COMMON, TOKEN))
        finally:
            path.write_bytes(original)
    saved = mapping.read_bytes()
    mapping.write_text(json.dumps({'schema': 1, 'users': {'0': pwd.getpwnam('daemon').pw_uid},
                                   'groups': {'0': pwd.getpwnam('daemon').pw_gid}}))
    try:
        fixture.LIVE.denied(lambda: prepare(received, parent, key, mapping, archive, tag))
    finally:
        mapping.write_bytes(saved)
    assert verify(package, *COMMON, TOKEN)['verified']


def checks(received, root, key):
    archive, tag = telegram_fixture(root)
    parent = root / 'complete-root'
    parent.mkdir(mode=0o700)
    mapping = mapping_file(parent)
    result = prepare(received, parent, key, mapping, archive, tag)
    assert result['prepared'] and result['telegramStateIncluded'] and not result['safeToActivate']
    package = Path(result['path'])
    assert package.stat().st_uid == 0 and package.stat().st_mode & 0o777 == 0o700
    assert prepare(received, parent, key, mapping, archive, tag)['reused']
    reject_changes(package, received, parent, key, mapping, archive, tag)
    telegram = package / 'telegram' / archive.name
    staged = root / 'telegram-restored'
    staged.mkdir(mode=0o700)
    destination = staged / f'telegram-state-{BOT}-{PAIR.OPERATION}'
    assert restore_staged(BOT, TOKEN, PAIR.OPERATION, PAIR.KEY, tag, telegram, destination)['staged']
    assert (destination / 'tree' / 'td.binlog').read_bytes() == b'synthetic closed Telegram state'
    for boundary in ('stage_created', 'source_copied', 'workspace_prepared', 'telegram_copied',
                     'ready_sealed', 'after_publish'):
        interruption(received, root, key, archive, tag, boundary)
    command_checks(received, root, key, archive, tag)
    return package
