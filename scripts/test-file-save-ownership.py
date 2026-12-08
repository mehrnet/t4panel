#!/usr/bin/env python3
"""Exercise atomic owner-preserving saves with disposable local agents."""
import importlib.util
import errno
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile

import test_pilot_php_editor as editor

SPEC = importlib.util.spec_from_file_location('tracked', Path(__file__).with_name('test-tracked-write-http.py'))
tracked = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tracked)


def setup(root):
    root.mkdir(mode=0o755)
    trees = root / 'trees'
    trees.mkdir(mode=0o755)
    tree = trees / editor.BOT
    tree.mkdir(mode=0o755)
    config = tree / 'config.php'
    config.write_text('before')
    editor.permit(tree, config)
    return trees, config


def unprivileged(binary, root):
    trees, config = setup(root)
    os.chown(config, 0, 0)
    subprocess.run(['setfacl', '-m', 'u:nobody:rw,u:www-data:rw', str(config)], check=True)
    os.setxattr(config, 'user.t4panel-binary', b'\x00metadata\xff')
    os.setxattr(config, 'user.t4panel-empty', b'')
    before = editor.metadata(config)
    inode = config.stat().st_ino
    agent = editor.Editor(binary, root, trees, tracked)
    try:
        assert agent.save(b'before', b'denied') == 403
        status, body = agent.worktrees.call(agent.base, 'POST', f'/v1/files/{editor.BOT}', agent.grant,
                                            {'action': 'copy', 'path': 'config.php', 'destination': 'copy.php'})
        agent.worktrees.expect(status, 403, body)
        assert not (config.parent / 'copy.php').exists()
        assert editor.metadata(config) == before and config.stat().st_ino == inode
        assert config.read_bytes() == b'before' and not list(config.parent.glob('.t4panel-save-*'))
        assert os.getxattr(config, 'user.t4panel-binary') == b'\x00metadata\xff'
        nobody = pwd.getpwnam('nobody')
        os.chown(config, nobody.pw_uid, nobody.pw_gid)
        before = editor.metadata(config)
        assert agent.save(b'before', b'after') == 200
        assert editor.metadata(config) == before and config.read_bytes() == b'after'
        assert os.getxattr(config, 'user.t4panel-binary') == b'\x00metadata\xff'
        assert os.getxattr(config, 'user.t4panel-empty') == b''
        assert agent.save(b'before', b'stale') == 409
        config.chmod(0o4640)
        before = config.stat()
        assert agent.save(b'after', b'denied-special-mode') == 403
        assert config.read_bytes() == b'after' and config.stat().st_mode == before.st_mode
        subprocess.run(['setfacl', '-m', 'd:u:www-data:rwX', str(config.parent)], check=True)
        subprocess.run(['setfacl', '-b', str(config)], check=True)
        config.chmod(0o640)
        assert access_acl(config) is None
        assert agent.save(b'after', b'no-inherited-acl') == 200
        assert access_acl(config) is None and config.stat().st_mode & 0o777 == 0o640
        assert os.getxattr(config, 'user.t4panel-binary') == b'\x00metadata\xff'
    finally:
        agent.close()


def privileged(binary, root):
    trees, config = setup(root)
    account = pwd.getpwnam('www-data')
    os.chown(config, account.pw_uid, account.pw_gid)
    before = editor.metadata(config)
    agent = editor.Editor(binary, root, trees, tracked, user=None)
    try:
        assert agent.save(b'before', b'after') == 200
        assert editor.metadata(config) == before and config.read_bytes() == b'after'
        assert not list(config.parent.glob('.t4panel-save-*'))
    finally:
        agent.close()


def access_acl(path):
    try:
        return os.getxattr(path, 'system.posix_acl_access')
    except OSError as error:
        if error.errno == errno.ENODATA:
            return None
        raise


def main():
    if os.geteuid() != 0 or len(sys.argv) != 2:
        raise SystemExit('requires root and a disposable agent binary')
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix='t4panel-file-owner-') as directory:
        root = Path(directory)
        root.chmod(0o755)
        copied = root / 't4panel-agent'
        shutil.copyfile(binary, copied)
        copied.chmod(0o755)
        unprivileged(copied, root / 'unprivileged')
        privileged(copied, root / 'privileged')
    print('file saves preserve owner, group, ACL and mode or fail without changing the original')


if __name__ == '__main__':
    main()
