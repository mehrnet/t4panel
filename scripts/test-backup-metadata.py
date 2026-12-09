#!/usr/bin/env python3
"""Exercise metadata-preserving bot backup manifests on disposable CI files."""
import base64
import copy
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
from unittest.mock import patch

import t4panel_backup_build as build
import t4panel_backup_manifest as spec
import t4panel_backup_metadata_validate as metadata
import t4panel_backup_restore as restore

BOT = '8863203143'


def reject(callback):
    try:
        callback()
    except (ValueError, OSError):
        return
    raise AssertionError('unsafe backup metadata was accepted')


def attrs(item):
    return {base64.b64decode(name): base64.b64decode(value) for name, value in item['xattrs']}


def fixture(root):
    tree = root / 'bot'
    tree.mkdir(mode=0o700)
    directory = tree / 'private'
    directory.mkdir(mode=0o750)
    config = directory / 'config.php'
    config.write_text('private fixture')
    config.chmod(0o640)
    (tree / 'config-link').symlink_to('private/config.php')
    os.setxattr(tree, 'user.t4panel.root', b'root value')
    os.setxattr(config, 'user.t4panel.fixture', b'file value')
    subprocess.run(['setfacl', '-m', 'u:nobody:r', str(config)], check=True)
    subprocess.run(['setfacl', '-m', 'd:u:nobody:rwx', str(directory)], check=True)
    sql = root / 'database.sql'
    sql.write_text('SELECT 1;\n')
    return tree, config, directory, sql


def check_record(manifest, tree, config, directory):
    assert manifest['schema'] == 2
    saved = manifest['filesystem']
    root = saved['root']
    assert (root['uid'], root['gid'], root['mode']) == (tree.stat().st_uid, tree.stat().st_gid, 0o700)
    assert attrs(root)[b'user.t4panel.root'] == b'root value'
    entries = {item['path']: item for item in saved['entries']}
    file_attrs = attrs(entries['private/config.php'])
    assert file_attrs[b'user.t4panel.fixture'] == b'file value'
    assert file_attrs[b'system.posix_acl_access'] == os.getxattr(config, 'system.posix_acl_access')
    assert attrs(entries['private'])[b'system.posix_acl_default'] == os.getxattr(directory, 'system.posix_acl_default')
    assert entries['config-link']['uid'] == (tree / 'config-link').lstat().st_uid


def check_validation(manifest):
    old = copy.deepcopy(manifest)
    old['schema'] = 1
    old.pop('filesystem')
    assert spec.validate(old) == old
    bad = copy.deepcopy(manifest)
    bad['filesystem']['entries'].pop()
    reject(lambda: spec.validate(bad))
    bad = copy.deepcopy(manifest)
    bad['filesystem']['root']['xattrs'] = [['not base64!', '']]
    reject(lambda: spec.validate(bad))
    bad = copy.deepcopy(manifest)
    name = base64.b64encode(b'user.duplicate').decode()
    bad['filesystem']['root']['xattrs'] = [[name, ''], [name, '']]
    reject(lambda: spec.validate(bad))
    bad = copy.deepcopy(manifest)
    bad['filesystem']['root']['xattrs'] = [[name, base64.b64encode(b'x' * (metadata.MAX_VALUE + 1)).decode()]]
    reject(lambda: spec.validate(bad))


def legacy_archive(root, tree, sql, manifest):
    old = copy.deepcopy(manifest)
    old['schema'] = 1
    old.pop('filesystem')
    encoded = spec.encode(old)
    archive_path = root / 'legacy.tar.gz'
    with tarfile.open(archive_path, 'w:gz') as archive:
        info = tarfile.TarInfo('manifest.json')
        info.size = len(encoded)
        archive.addfile(info, io.BytesIO(encoded))
        archive.add(sql, arcname='database.sql')
        build.add_worktree(archive, tree, old['files'])
    assert restore.restore(archive_path, root / 'legacy-restored', BOT) == old
    assert (root / 'legacy-restored/tree/private/config.php').read_text() == 'private fixture'


def check_changed_metadata(root, tree, config, sql):
    original = build.add_worktree
    def alter(archive, path, entries):
        original(archive, path, entries)
        os.setxattr(config, 'user.t4panel.fixture', b'changed during backup')
    destination = root / 'changed.tar.gz'
    try:
        with patch.object(build, 'add_worktree', side_effect=alter):
            reject(lambda: build.build(BOT, tree, sql, destination))
        assert not destination.exists()
    finally:
        os.setxattr(config, 'user.t4panel.fixture', b'file value')


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-backup-metadata-') as name:
        root = Path(name)
        tree, config, directory, sql = fixture(root)
        archive = root / 'backup.tar.gz'
        manifest = build.build(BOT, tree, sql, archive)
        check_record(manifest, tree, config, directory)
        check_validation(manifest)
        assert restore.restore(archive, root / 'restored', BOT) == manifest
        assert (root / 'restored/tree/private/config.php').read_text() == 'private fixture'
        legacy_archive(root, tree, sql, manifest)
        check_changed_metadata(root, tree, config, sql)
    print('backup retained source ownership and ACL/xattr metadata; legacy archives and mutation rejection passed')


if __name__ == '__main__':
    main()
