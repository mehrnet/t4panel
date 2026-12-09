#!/usr/bin/env python3
"""Check isolated target-account observation against disposable OS identities."""
import copy
import grp
import importlib.util
import os
from pathlib import Path
import pwd
import subprocess
import tempfile

import t4panel_recovery_target_identity as target

spec = importlib.util.spec_from_file_location('identity_fixture', Path(__file__).with_name('test-recovery-identity-map.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
BOT = fixture.BOT
TENANT = 't4b' + BOT
AGENT = 't4panel-agent'
PEER = 't4panel-test-peer'


def command(*args):
    subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)


def available(name):
    try:
        pwd.getpwnam(name)
    except KeyError:
        pass
    else:
        raise RuntimeError('refusing to alter an existing account')
    try:
        grp.getgrnam(name)
    except KeyError:
        pass
    else:
        raise RuntimeError('refusing to alter an existing group')


def provision(name):
    command('groupadd', '--system', name)
    try:
        command('useradd', '--system', '--no-create-home', '--home-dir', '/nonexistent',
                '--shell', '/usr/sbin/nologin', '--gid', name, name)
    except BaseException:
        command('groupdel', name)
        raise


def remove_group(name):
    try:
        grp.getgrnam(name)
    except KeyError:
        return
    command('groupdel', name)


def mapping():
    return {'schema': 1, 'users': {'0': pwd.getpwnam(TENANT).pw_uid,
                                    str(pwd.getpwnam('daemon').pw_uid): pwd.getpwnam(AGENT).pw_uid},
            'groups': {'0': grp.getgrnam(TENANT).gr_gid,
                       str(grp.getgrnam('daemon').gr_gid): grp.getgrnam(AGENT).gr_gid}}


def merged_owners(root):
    tree = root / 'mixed-tree'
    tree.mkdir(mode=0o700)
    entry = tree / 'file'
    entry.write_text('fixture')
    source_uid, source_gid = pwd.getpwnam('daemon').pw_uid, grp.getgrnam('daemon').gr_gid
    os.chown(entry, source_uid, source_gid)
    sql = root / 'mixed.sql'
    sql.write_text('SELECT 1;\n')
    manifest = fixture.build.build(BOT, tree, sql, root / 'mixed.tar.gz')
    document = {'schema': 1, 'allowOwnerMerge': True,
                'users': {'0': pwd.getpwnam(TENANT).pw_uid, str(source_uid): pwd.getpwnam(TENANT).pw_uid},
                'groups': {'0': grp.getgrnam(TENANT).gr_gid, str(source_gid): grp.getgrnam(TENANT).gr_gid}}
    assert target.check_plan(BOT, manifest, document)['tenantIdentityObserved']
    document['allowOwnerMerge'] = False
    fixture.reject(lambda: target.check_plan(BOT, manifest, document))


def exercise(root):
    _tree, _file, manifest = fixture.fixture(root)
    document = mapping()
    result = target.check_plan(BOT, manifest, document)
    assert result['tenantIdentityObserved'] and not result['serviceStateVerified'] and not result['safeToActivate']
    merged_owners(root)
    bad = copy.deepcopy(document)
    bad['users'][str(pwd.getpwnam('daemon').pw_uid)] = pwd.getpwnam('www-data').pw_uid
    fixture.reject(lambda: target.check_plan(BOT, manifest, bad))
    bad_manifest = copy.deepcopy(manifest)
    bad_manifest['filesystem']['entries'][0]['uid'] = pwd.getpwnam('daemon').pw_uid
    fixture.reject(lambda: target.check_plan(BOT, bad_manifest, document))
    fixture.reject(lambda: target.check_plan('123', manifest, document))
    command('useradd', '--system', '--no-create-home', '--home-dir', '/nonexistent',
            '--shell', '/usr/sbin/nologin', '--gid', TENANT, PEER)
    try:
        fixture.reject(lambda: target.check_plan(BOT, manifest, document))
    finally:
        command('userdel', PEER)
    command('useradd', '--system', '--no-create-home', '--home-dir', '/nonexistent',
            '--shell', '/usr/sbin/nologin', '--gid', AGENT, PEER)
    try:
        fixture.reject(lambda: target.check_plan(BOT, manifest, document))
    finally:
        command('userdel', PEER)
    command('groupadd', '--system', PEER)
    try:
        command('usermod', '-a', '-G', PEER, TENANT)
        fixture.reject(lambda: target.check_plan(BOT, manifest, document))
    finally:
        command('usermod', '-G', '', TENANT)
        command('groupdel', PEER)


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    for name in (TENANT, AGENT, PEER):
        available(name)
    created = []
    try:
        for name in (TENANT, AGENT):
            provision(name)
            created.append(name)
        with tempfile.TemporaryDirectory(prefix='t4-target-identity-') as name:
            exercise(Path(name))
    finally:
        for name in reversed(created):
            command('userdel', name)
            remove_group(name)
    print('dedicated target tenant observed; unrelated and shared identities rejected')


if __name__ == '__main__':
    main()
