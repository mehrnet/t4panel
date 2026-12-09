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
    prepared = command(base + ['prepare-mapped-workspace'] + common + ['--mapping-file', str(mapping)])
    assert prepared['metadataApplied'] and not prepared['safeToActivate']
    observed = command(base + ['check-mapped-target'] + common)
    assert observed['mappedSetVerified'] and observed['tenantIdentityObserved']
    assert not observed['serviceStateVerified'] and not observed['safeToActivate']


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    USERS.available(USERS.TENANT)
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
