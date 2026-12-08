#!/usr/bin/env python3
"""Exercise atomic owner-preserving saves with disposable local agents."""
import importlib.util
import os
from pathlib import Path
import pwd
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
    before = editor.metadata(config)
    inode = config.stat().st_ino
    agent = editor.Editor(binary, root, trees, tracked)
    try:
        assert agent.save(b'before', b'denied') == 403
        assert editor.metadata(config) == before and config.stat().st_ino == inode
        assert config.read_bytes() == b'before' and not list(config.parent.glob('.t4panel-save-*'))
        nobody = pwd.getpwnam('nobody')
        os.chown(config, nobody.pw_uid, nobody.pw_gid)
        before = editor.metadata(config)
        assert agent.save(b'before', b'after') == 200
        assert editor.metadata(config) == before and config.read_bytes() == b'after'
        assert agent.save(b'before', b'stale') == 409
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


def main():
    if os.geteuid() != 0 or len(sys.argv) != 2:
        raise SystemExit('requires root and a disposable agent binary')
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix='t4panel-file-owner-') as directory:
        root = Path(directory)
        root.chmod(0o755)
        unprivileged(binary, root / 'unprivileged')
        privileged(binary, root / 'privileged')
    print('file saves preserve owner, group, ACL and mode or fail without changing the original')


if __name__ == '__main__':
    main()
