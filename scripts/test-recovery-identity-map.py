#!/usr/bin/env python3
"""Exercise POSIX ACL identity translation on disposable GitHub runners."""
import base64
import copy
import grp
import json
import os
from pathlib import Path
import pwd
import subprocess
import tempfile

import t4panel_backup_build as build
import t4panel_backup_restore as restore
import t4panel_recovery_identity_apply as apply
import t4panel_recovery_identity_acl as acl
import t4panel_recovery_identity_map as identity

BOT = '8863203143'


def reject(callback):
    try:
        callback()
    except (ValueError, OSError):
        return
    raise AssertionError('unsafe identity mapping was accepted')


def fixture(root):
    tree = root / 'tree'
    tree.mkdir(mode=0o711)
    config = tree / 'config.php'
    config.write_text('fixture')
    config.chmod(0o640)
    subprocess.run(['setfacl', '-m', 'u:daemon:r,g:daemon:r', str(config)], check=True)
    subprocess.run(['setfacl', '-m', 'd:u:daemon:rwx,d:g:daemon:rx', str(tree)], check=True)
    os.setxattr(config, 'user.test', b'fixture')
    sql = root / 'snapshot.sql'
    sql.write_text('SELECT 1;\n')
    return tree, config, build.build(BOT, tree, sql, root / 'backup.tar.gz')


def map_document():
    return {'schema': 1, 'users': {'0': pwd.getpwnam('nobody').pw_uid,
                                    str(pwd.getpwnam('daemon').pw_uid): pwd.getpwnam('www-data').pw_uid},
            'groups': {'0': grp.getgrnam('nogroup').gr_gid,
                       str(grp.getgrnam('daemon').gr_gid): grp.getgrnam('www-data').gr_gid}}


def values(item):
    return {base64.b64decode(name): base64.b64decode(value) for name, value in item['xattrs']}


def mapped(manifest, document):
    result = identity.plan(manifest, document)
    assert result['root']['uid'] == pwd.getpwnam('nobody').pw_uid
    assert result['root']['gid'] == grp.getgrnam('nogroup').gr_gid
    item = next(entry for entry in result['entries'] if entry['path'] == 'config.php')
    assert values(item)[b'user.test'] == b'fixture'
    access = acl.read_acl(values(item)[identity.ACCESS])
    default = acl.read_acl(values(result['root'])[identity.DEFAULT])
    for entries in (access, default):
        assert any(tag == acl.USER and value == pwd.getpwnam('www-data').pw_uid for tag, _perm, value in entries)
        assert any(tag == acl.GROUP and value == grp.getgrnam('www-data').gr_gid for tag, _perm, value in entries)


def invalid(manifest, document, config):
    bad = copy.deepcopy(document)
    bad['users']['0'] = 0
    reject(lambda: identity.plan(manifest, bad))
    bad = copy.deepcopy(document)
    bad['groups']['0'] = 0
    reject(lambda: identity.plan(manifest, bad))
    bad = copy.deepcopy(document)
    bad['users']['01'] = pwd.getpwnam('daemon').pw_uid
    reject(lambda: identity.plan(manifest, bad))
    bad = copy.deepcopy(document)
    del bad['users'][str(pwd.getpwnam('daemon').pw_uid)]
    reject(lambda: identity.plan(manifest, bad))
    bad = copy.deepcopy(document)
    bad['users'][str(pwd.getpwnam('daemon').pw_uid)] = bad['users']['0']
    reject(lambda: identity.plan(manifest, bad))
    bad = copy.deepcopy(manifest)
    bad['schema'] = 1
    del bad['filesystem']
    reject(lambda: identity.plan(bad, document))
    bad = copy.deepcopy(manifest)
    item = next(entry for entry in bad['filesystem']['entries'] if entry['path'] == 'config.php')
    item['xattrs'].append([base64.b64encode(b'trusted.unknown').decode(), ''])
    item['xattrs'].sort(key=lambda entry: base64.b64decode(entry[0]))
    reject(lambda: identity.plan(bad, document))
    reject(lambda: acl.translate(b'bad', {}, {}))
    original_acl = os.getxattr(config, 'system.posix_acl_access')
    reject(lambda: acl.translate(original_acl[:-1], {}, {}))
    reject(lambda: acl.translate(original_acl, {}, {}, mode=config.stat().st_mode ^ 0o400))


def protected_mapping(root, document):
    path = root / 'mapping.json'
    path.write_text(json.dumps(document))
    path.chmod(0o600)
    assert identity.read_mapping(path) == document
    path.chmod(0o644)
    reject(lambda: identity.read_mapping(path))


def owner_merge(root, manifest):
    tree = root / 'merge-source'
    tree.mkdir(mode=0o700)
    entry = tree / 'file'
    entry.write_text('fixture')
    source_uid = pwd.getpwnam('daemon').pw_uid
    source_gid = grp.getgrnam('daemon').gr_gid
    os.chown(entry, source_uid, source_gid)
    sql = root / 'merge.sql'
    sql.write_text('SELECT 1;\n')
    archive = root / 'merge.tar.gz'
    mixed = build.build(BOT, tree, sql, archive)
    document = {'schema': 1, 'allowOwnerMerge': True,
                'users': {'0': pwd.getpwnam('nobody').pw_uid, str(source_uid): pwd.getpwnam('nobody').pw_uid},
                'groups': {'0': grp.getgrnam('nogroup').gr_gid, str(source_gid): grp.getgrnam('nogroup').gr_gid}}
    expected = identity.plan(mixed, document)
    assert expected['root']['uid'] == expected['entries'][0]['uid'] == pwd.getpwnam('nobody').pw_uid
    assert expected['root']['gid'] == expected['entries'][0]['gid'] == grp.getgrnam('nogroup').gr_gid
    operation = 'a' * 32
    stage = root / f'.mapping-recovery-{BOT}-{operation}'
    stage.mkdir(mode=0o700)
    restore.restore(archive, stage / 'tree', BOT)
    assert apply.apply(stage, BOT, operation, mixed, document)['metadataApplied']
    apply.verify_tree(stage / 'tree' / 'tree', mixed, expected)
    reject(lambda: identity.plan(manifest, document))
    document['allowOwnerMerge'] = False
    reject(lambda: identity.plan(mixed, document))
    document['allowOwnerMerge'] = 1
    reject(lambda: identity.plan(mixed, document))


def equivalent_merged_acl(root):
    tree = root / 'merge-acl-source'
    tree.mkdir(mode=0o700)
    entry = tree / 'config.php'
    entry.write_text('fixture')
    source_uid = pwd.getpwnam('daemon').pw_uid
    source_gid = grp.getgrnam('daemon').gr_gid
    os.chown(entry, source_uid, source_gid)
    entry.chmod(0o660)
    subprocess.run(['setfacl', '-m', 'u:daemon:rwx', str(tree)], check=True)
    subprocess.run(['setfacl', '-m', 'u:daemon:r', str(entry)], check=True)
    sql = root / 'merge-acl.sql'
    sql.write_text('SELECT 1;\n')
    archive = root / 'merge-acl.tar.gz'
    manifest = build.build(BOT, tree, sql, archive)
    document = {'schema': 1, 'allowOwnerMerge': True,
                'users': {'0': pwd.getpwnam('nobody').pw_uid, str(source_uid): pwd.getpwnam('nobody').pw_uid},
                'groups': {'0': grp.getgrnam('nogroup').gr_gid, str(source_gid): grp.getgrnam('nogroup').gr_gid}}
    expected = identity.plan(manifest, document)
    operation = 'b' * 32
    stage = root / f'.mapping-recovery-{BOT}-{operation}'
    stage.mkdir(mode=0o700)
    restore.restore(archive, stage / 'tree', BOT)
    assert apply.apply(stage, BOT, operation, manifest, document)['metadataApplied']
    apply.verify_tree(stage / 'tree' / 'tree', manifest, expected)
    subprocess.run(['setfacl', '-m', 'u:daemon:rx', str(tree)], check=True)
    mismatch = build.build(BOT, tree, sql, root / 'merge-acl-mismatch.tar.gz')
    reject(lambda: identity.plan(mismatch, document))


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-identity-map-') as name:
        root = Path(name)
        tree, config, manifest = fixture(root)
        document = map_document()
        before = (tree.stat().st_uid, config.stat().st_uid, os.getxattr(config, 'system.posix_acl_access'))
        mapped(manifest, document)
        invalid(manifest, document, config)
        protected_mapping(root, document)
        owner_merge(root, manifest)
        equivalent_merged_acl(root)
        assert before == (tree.stat().st_uid, config.stat().st_uid, os.getxattr(config, 'system.posix_acl_access'))
    print('explicit identity and POSIX ACL mapping validated without changing the source tree')


if __name__ == '__main__':
    main()
