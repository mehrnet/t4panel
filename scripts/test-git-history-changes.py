#!/usr/bin/env python3
"""Exercise bounded Git status against a disposable tenant worktree."""
import hashlib
import os
from pathlib import Path
import pwd
import subprocess

from t4panel_git_changes import MAX_ENTRIES, changes, parse

BOT = '7654321098'


def write(path, content):
    path.write_text(content)
    user = pwd.getpwnam('t4b' + BOT)
    os.chown(path, user.pw_uid, user.pw_gid)


def conflict(tree, git, settings):
    name = 't4b' + BOT
    git(tree, name, 'config', 'core.fsmonitor', 'false')
    git(tree, name, 'reset', '--hard', '-q', 'HEAD')
    branch = git(tree, name, 'symbolic-ref', '--short', 'HEAD')
    git(tree, name, 'checkout', '-qb', 'fixture-conflict')
    write(tree / 'tracked.php', 'branch version\n')
    git(tree, name, 'commit', '-qam', 'branch change')
    git(tree, name, 'checkout', '-q', branch)
    write(tree / 'tracked.php', 'main version\n')
    git(tree, name, 'commit', '-qam', 'main change')
    try:
        git(tree, name, 'merge', 'fixture-conflict')
    except subprocess.CalledProcessError:
        pass
    else:
        raise AssertionError('synthetic merge unexpectedly succeeded')
    entry = next(item for item in changes(BOT, config=settings)['changes'] if item['path'] == 'tracked.php')
    assert (entry['index'], entry['worktree']) == ('U', 'U')


def exercise(root, git, fail):
    tree = root / BOT
    settings = {'worktreeRoot': str(root), 'bots': {BOT: 't4b' + BOT}}
    name = 't4b' + BOT
    for filename in ('tracked.php', 'staged.php', 'deleted.php'):
        write(tree / filename, 'original\n')
    write(tree / '.gitignore', 'ignored.txt\n')
    write(tree / '.gitattributes', '*.php filter=hostile\n')
    git(tree, name, 'add', '.gitignore', '.gitattributes', 'tracked.php', 'staged.php', 'deleted.php')
    git(tree, name, 'commit', '-qm', 'tracked fixture')
    write(tree / 'tracked.php', 'modified\n')
    write(tree / 'staged.php', 'staged\n')
    git(tree, name, 'add', 'staged.php')
    (tree / 'deleted.php').unlink()
    write(tree / 'untracked.txt', 'new\n')
    write(tree / 'ignored.txt', 'ignored\n')
    marker, executable = tree / 'unexpected-execution', root / 'hostile-git-monitor'
    executable.write_text('#!/bin/sh\ntouch ' + str(marker) + '\n')
    executable.chmod(0o755)
    git(tree, name, 'config', 'core.fsmonitor', str(executable))
    index = tree / '.git/index'
    before = (hashlib.sha256(index.read_bytes()).digest(), index.stat().st_mtime_ns)
    result = changes(BOT, config=settings)
    after = (hashlib.sha256(index.read_bytes()).digest(), index.stat().st_mtime_ns)
    assert result['state'] == 'ready' and not result['truncated'] and before == after
    actual = {item['path']: (item['index'], item['worktree']) for item in result['changes']}
    assert actual == {'tracked.php': (' ', 'M'), 'staged.php': ('M', ' '),
                      'deleted.php': (' ', 'D'), 'untracked.txt': ('?', '?')}
    assert not marker.exists()
    filter_marker = tree / 'unexpected-filter'
    git(tree, name, 'config', 'filter.hostile.clean', 'touch ' + str(filter_marker) + '; cat')
    fail(lambda: changes(BOT, config=settings))
    assert not filter_marker.exists()
    git(tree, name, 'config', '--unset', 'filter.hostile.clean')
    entries, truncated = parse(b''.join(f'?? item-{i}\0'.encode() for i in range(MAX_ENTRIES + 1)))
    assert len(entries) == MAX_ENTRIES and truncated
    fail(parse, b'?? ../outside\0')
    fail(parse, b'?? missing-terminator')
    fail(parse, b'XX bad-status\0')
    conflict(tree, git, settings)
