#!/usr/bin/env python3
"""Exercise immutable file previews in a disposable bot-owned repository."""
import base64
import hashlib
import os
import pwd

from t4panel_git_preview import MAX_BYTES, preview

BOT = '8863203143'


def write(path, content):
    path.write_bytes(content)
    user = pwd.getpwnam('t4b' + BOT)
    os.chown(path, user.pw_uid, user.pw_gid)


def exercise(root, git, fail):
    tree = root / BOT
    name = 't4b' + BOT
    settings = {'worktreeRoot': str(root), 'bots': {BOT: name}}
    original = 'Original فارسی <script>\n'.encode()
    write(tree / 'historical.txt', original)
    write(tree / 'binary.dat', b'\x00\xff')
    write(tree / 'large.dat', b'x' * (MAX_BYTES + 1))
    write(tree / 'empty.txt', b'')
    write(tree / '.gitattributes', b'*.txt filter=hostile\n')
    (tree / 'peer-link').symlink_to(root / '8973044179' / 'secret')
    git(tree, name, '-c', 'core.fsmonitor=false', 'add',
        '.gitattributes', 'historical.txt', 'binary.dat', 'large.dat', 'empty.txt', 'peer-link')
    git(tree, name, '-c', 'core.fsmonitor=false', 'commit', '-qm', 'preview fixture')
    commit = git(tree, name, 'rev-parse', 'HEAD')
    tree_hash = git(tree, name, 'rev-parse', 'HEAD^{tree}')
    write(tree / 'historical.txt', b'new live file')
    index = tree / '.git/index'
    before = hashlib.sha256(index.read_bytes()).digest()
    result = preview(BOT, commit, 'historical.txt', config=settings)
    assert result['state'] == 'ready' and base64.b64decode(result['content']) == original
    assert base64.b64decode(preview(BOT, commit, 'empty.txt', config=settings)['content']) == b''
    assert preview(BOT, commit, 'binary.dat', config=settings)['state'] == 'binary'
    assert preview(BOT, commit, 'large.dat', config=settings)['state'] == 'too_large'
    link = preview(BOT, commit, 'peer-link', config=settings)
    assert base64.b64decode(link['content']) == str(root / '8973044179' / 'secret').encode()
    for invalid in ('', '/etc/passwd', '../secret', 'a/../secret', 'a//b', 'a/', 'a\nb', 'x' * 4097):
        fail(lambda: preview(BOT, commit, invalid, config=settings))
    for invalid in ('HEAD', 'A' * 40, tree_hash):
        fail(lambda: preview(BOT, invalid, 'historical.txt', config=settings))
    fail(lambda: preview(BOT, commit, 'missing.txt', config=settings))
    fail(lambda: preview('8973044179', commit, 'historical.txt', config=settings))
    marker = tree / 'unexpected-preview-filter'
    git(tree, name, 'config', 'filter.hostile.smudge', 'touch ' + str(marker) + '; cat')
    assert preview(BOT, commit, 'historical.txt', config=settings)['state'] == 'ready'
    assert not marker.exists() and hashlib.sha256(index.read_bytes()).digest() == before
