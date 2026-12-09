#!/usr/bin/env python3
"""Exercise mapped target identity checking through the recovery CLI."""
import grp
import importlib.util
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile

from t4panel_telegram_state_snapshot import capture

def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


USERS = load('target_identity_fixture', 'test-recovery-target-identity.py')
INBOX = load('target_inbox_fixture', 'test-recovery-inbox-tls.py')


def command(args):
    result = subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    return json.loads(result.stdout)


def reject_without_fowner(args, workspace, prefix):
    result = subprocess.run(['setpriv', '--bounding-set=-fowner', *args], capture_output=True, timeout=30)
    assert result.returncode != 0
    assert b'identity mapping requires CAP_CHOWN, CAP_DAC_OVERRIDE and CAP_FOWNER' in result.stderr
    assert not any(path.name.startswith(prefix) for path in workspace.iterdir())


def complete_package(root, source, workspace, key, mapping):
    state, archives, config = (root / part for part in ('state', 'archives', 'config'))
    for path in (state, archives, config):
        path.mkdir(mode=0o700)
    token = INBOX.BOT + ':' + 'A' * 24
    service = pwd.getpwnam('nobody')
    os.chown(state, service.pw_uid, service.pw_gid)
    tree = state / token
    tree.mkdir(mode=0o700)
    os.chown(tree, service.pw_uid, service.pw_gid)
    (tree / 'td.binlog').write_bytes(b'synthetic')
    os.chown(tree / 'td.binlog', service.pw_uid, service.pw_gid)
    snapshot = capture(INBOX.BOT, token, INBOX.OPERATION, INBOX.KEY, state, archives,
                       service_uid=service.pw_uid, service_gid=service.pw_gid)
    settings = {'schema': 1, 'botId': INBOX.BOT, 'token': token, 'target': 'http://127.0.0.1:8080/bot',
                'apiHost': '127.0.0.1', 'apiPort': 48081}
    path = config / (INBOX.BOT + '.json')
    path.write_text(json.dumps(settings))
    path.chmod(0o600)
    base = [sys.executable, str(Path(__file__).with_name('transfer-recovery-pair.py'))]
    common = ['--bot-id', INBOX.BOT, '--source', INBOX.SOURCE, '--target', INBOX.TARGET,
              '--epoch', str(INBOX.EPOCH), '--operation', INBOX.OPERATION, '--key-file', str(key),
              '--workspace-dir', str(workspace), '--webhook-config-dir', str(config)]
    archive = archives / f'telegram-state-{INBOX.BOT}-{INBOX.OPERATION}.tar.gz'
    create = base + ['prepare-complete-workspace'] + common + [
        '--capture-dir', str(source), '--mapping-file', str(mapping),
        '--telegram-archive', str(archive), '--telegram-tag', snapshot['tag']]
    reject_without_fowner(create, workspace, '.complete-recovery-')
    result = command(create)
    observed = command(base + ['check-complete-target'] + common)
    assert observed['verified'] and observed['tenantIdentityObserved'] and observed['telegramStateIncluded']
    assert not observed['serviceStateVerified'] and not observed['safeToActivate']
    return base, common, Path(result['path'])


def reject_complete_target(base, common, package):
    archive = next((package / 'telegram').iterdir())
    original = archive.read_bytes()
    archive.write_bytes(original + b'altered')
    try:
        assert subprocess.run(base + ['check-complete-target'] + common, capture_output=True).returncode != 0
    finally:
        archive.write_bytes(original)
    USERS.command('useradd', '--system', '--no-create-home', '--home-dir', '/nonexistent',
                  '--shell', '/usr/sbin/nologin', '--gid', USERS.TENANT, USERS.PEER)
    try:
        assert subprocess.run(base + ['check-complete-target'] + common, capture_output=True).returncode != 0
    finally:
        USERS.command('userdel', USERS.PEER)
    assert command(base + ['check-complete-target'] + common)['tenantIdentityObserved']


def exercise(root):
    source = INBOX.fixture(root / 'source')
    workspace = root / 'mapped'
    workspace.mkdir(mode=0o700)
    key, mapping = root / 'key', root / 'mapping'
    key.write_bytes(INBOX.KEY)
    key.chmod(0o600)
    mapping.write_text(json.dumps({'schema': 1, 'users': {'0': pwd.getpwnam(USERS.TENANT).pw_uid},
                                   'groups': {'0': grp.getgrnam(USERS.TENANT).gr_gid}}))
    mapping.chmod(0o600)
    base = [sys.executable, str(Path(__file__).with_name('transfer-recovery-pair.py'))]
    common = ['--bot-id', INBOX.BOT, '--source', INBOX.SOURCE, '--target', INBOX.TARGET,
              '--epoch', str(INBOX.EPOCH), '--operation', INBOX.OPERATION, '--key-file', str(key),
              '--capture-dir', str(source), '--workspace-dir', str(workspace)]
    create = base + ['prepare-mapped-workspace'] + common + ['--mapping-file', str(mapping)]
    reject_without_fowner(create, workspace, '.mapping-recovery-')
    prepared = command(create)
    assert prepared['metadataApplied'] and not prepared['safeToActivate']
    observed = command(base + ['check-mapped-target'] + common)
    assert observed['mappedSetVerified'] and observed['tenantIdentityObserved']
    assert not observed['serviceStateVerified'] and not observed['safeToActivate']
    base, common, package = complete_package(root, source, workspace, key, mapping)
    reject_complete_target(base, common, package)


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    USERS.available(USERS.TENANT)
    USERS.available(USERS.PEER)
    USERS.provision(USERS.TENANT)
    try:
        with tempfile.TemporaryDirectory(prefix='t4-target-command-') as name:
            exercise(Path(name))
    finally:
        USERS.command('userdel', USERS.TENANT)
        USERS.remove_group(USERS.TENANT)
    print('authenticated mapped recovery target identity checked through the CLI')


if __name__ == '__main__':
    main()
