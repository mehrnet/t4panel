#!/usr/bin/env python3
"""Exercise Git history on an isolated runner with genuinely distinct UIDs."""
import json
import importlib.util
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import tempfile

from t4panel_git_config import identity, load, open_git
from t4panel_git_history import _page, history
from t4panel_git_changes import changes
from t4panel_git_exec import MAX_OUTPUT, _read

BOT, PEER, THIRD = '8863203143', '8973044179', '7654321098'
NAMES = ('t4panel-agent', 't4b' + BOT, 't4b' + PEER, 't4b' + THIRD)
spec = importlib.util.spec_from_file_location('git_changes_fixture', Path(__file__).with_name('test-git-history-changes.py'))
CHANGES = importlib.util.module_from_spec(spec)
spec.loader.exec_module(CHANGES)
spec = importlib.util.spec_from_file_location('git_preview_fixture', Path(__file__).with_name('test-git-history-preview.py'))
PREVIEW = importlib.util.module_from_spec(spec)
spec.loader.exec_module(PREVIEW)


def fail(function, *args):
    try:
        function(*args)
    except (ValueError, PermissionError, OSError, TimeoutError):
        return
    raise AssertionError('unsafe operation unexpectedly succeeded')


def users():
    for name in NAMES:
        try:
            pwd.getpwnam(name)
        except KeyError:
            subprocess.run(['useradd', '--system', '--user-group', '--no-create-home', name], check=True)
        else:
            raise RuntimeError('refusing to alter an existing account')


def git(tree, name, *arguments):
    account = pwd.getpwnam(name)
    env = {'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent', 'GIT_CONFIG_NOSYSTEM': '1',
           'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_AUTHOR_NAME': 'Owner', 'GIT_AUTHOR_EMAIL': 'owner@example.invalid',
           'GIT_COMMITTER_NAME': 'Owner', 'GIT_COMMITTER_EMAIL': 'owner@example.invalid'}
    result = subprocess.run(['/usr/bin/git', '-C', str(tree), *arguments], user=account.pw_uid,
                            group=account.pw_gid, extra_groups=(), env=env, capture_output=True, check=True)
    return result.stdout.decode().strip()


def tree_for(root, bot):
    tree = root / bot
    tree.mkdir(mode=0o700)
    account = pwd.getpwnam('t4b' + bot)
    os.chown(tree, account.pw_uid, account.pw_gid)
    return tree


def make_repository(tree, bot, count):
    name = 't4b' + bot
    git(tree, name, 'init', '-q')
    for number in range(count):
        git(tree, name, 'commit', '-q', '--allow-empty', '-m', f'fixture {bot} {number}')


def check_history(root):
    tree, peer, third = tree_for(root, BOT), tree_for(root, PEER), tree_for(root, THIRD)
    settings = {'worktreeRoot': str(root), 'bots': {bot: 't4b' + bot for bot in (BOT, PEER, THIRD)}}
    assert history(BOT, config=settings)['state'] == 'not_repository'
    assert changes(BOT, config=settings)['state'] == 'not_repository'
    git(tree, 't4b' + BOT, 'init', '-q')
    assert history(BOT, config=settings)['state'] == 'no_head'
    shutil.rmtree(tree / '.git')
    make_repository(tree, BOT, 55)
    make_repository(peer, PEER, 1)
    make_repository(third, THIRD, 1)
    name = 't4b' + BOT
    marker = tree / 'should-not-run'
    executable = tree / 'malicious'
    executable.write_text('#!/bin/sh\ntouch ' + str(marker) + '\n')
    executable.chmod(0o755)
    git(tree, name, 'config', 'core.fsmonitor', str(executable))
    git(tree, name, 'config', 'core.pager', str(executable))
    git(tree, name, 'config', 'log.showSignature', 'true')
    before = git(tree, name, '-c', 'core.fsmonitor=false', 'status', '--porcelain')
    page = history(BOT, config=settings)
    assert page['state'] == 'ready' and len(page['commits']) == 50 and page['nextCursor']
    assert page['commits'][0]['subject'] == f'fixture {BOT} 54'
    assert not marker.exists() and git(tree, name, '-c', 'core.fsmonitor=false', 'status', '--porcelain') == before
    git(tree, name, 'commit', '-q', '--allow-empty', '-m', 'new commit after first page')
    more = history(BOT, page['nextCursor'], config=settings)
    assert len(more['commits']) == 5 and more['nextCursor'] is None
    assert more['commits'][-1]['subject'] == f'fixture {BOT} 0'
    assert not ({item['id'] for item in page['commits']} & {item['id'] for item in more['commits']})
    assert history(PEER, config=settings)['commits'][0]['subject'] == f'fixture {PEER} 0'
    assert history(THIRD, config=settings)['commits'][0]['subject'] == f'fixture {THIRD} 0'
    unavailable = {**settings, 'bots': {**settings['bots'], '7654321099': 't4b7654321099'}}
    assert history(BOT, config=unavailable)['state'] == 'ready'
    fail(lambda: history('7654321099', config=unavailable))
    fail(lambda: history(BOT, 'a' * 40 + ':100001', config=settings))
    fail(identity, '12345', settings['bots'])
    check_identity_guards(settings)
    check_git_directory_isolation(root, tree, peer, settings)
    CHANGES.exercise(root, git, fail)
    PREVIEW.exercise(root, git, fail)


def check_identity_guards(settings):
    group = str(pwd.getpwnam('t4b' + BOT).pw_gid)
    subprocess.run(['useradd', '--system', '--no-create-home', '--gid', group, 't4synthetic-group'], check=True)
    try:
        fail(identity, BOT, settings['bots'])
    finally:
        subprocess.run(['userdel', 't4synthetic-group'], check=True)
    subprocess.run(['groupadd', '--system', '--non-unique', '--gid', group, 't4synthetic-alias'], check=True)
    try:
        fail(identity, BOT, settings['bots'])
    finally:
        subprocess.run(['groupdel', '--force', 't4synthetic-alias'], check=True)


def check_git_directory_isolation(root, tree, peer, settings):
    gitdir, saved = tree / '.git', tree / '.git-saved'
    gitdir.rename(saved)
    gitdir.symlink_to(peer / '.git')
    try:
        fail(open_git, root, BOT)
    finally:
        gitdir.unlink()
        saved.rename(gitdir)
    # A hostile tenant cannot use Git alternates and a foreign HEAD to read a peer's private history.
    original = (gitdir / 'HEAD').read_text()
    peer_hash = git(peer, 't4b' + PEER, 'rev-parse', 'HEAD')
    (gitdir / 'HEAD').write_text(peer_hash + '\n')
    (gitdir / 'objects/info/alternates').write_text(str(peer / '.git/objects') + '\n')
    try:
        try:
            result = history(BOT, config=settings)
            assert all(item['id'] != peer_hash for item in result['commits'])
        except ValueError:
            pass
    finally:
        (gitdir / 'HEAD').write_text(original)
        (gitdir / 'objects/info/alternates').unlink()


def check_config(root):
    path = root / 'settings.json'
    document = {'schema': 1, 'worktreeRoot': '/t4panel',
                'bots': {bot: 't4b' + bot for bot in (BOT, PEER, THIRD)}}
    path.write_text(json.dumps(document))
    path.chmod(0o600)
    assert load(path) == document
    path.chmod(0o644)
    fail(load, path)
    path.chmod(0o600)
    document['bots'][BOT] = 'www-data'
    path.write_text(json.dumps(document))
    fail(load, path)
    document['bots'] = {str(10000000000 + i): 't4b' + str(10000000000 + i) for i in range(2048)}
    path.write_text(json.dumps(document))
    assert len(load(path)['bots']) == 2048
    document['bots']['12345'] = 't4b12345'
    path.write_text(json.dumps(document))
    fail(load, path)
    path.unlink()
    path.symlink_to('/etc/passwd')
    fail(load, path)


def check_bounds():
    limited = _page(BOT, 'a' * 40, 100000, [{}] * 51)
    assert limited['truncated'] and limited['nextCursor'] is None and len(limited['commits']) == 50
    for code, timeout in [('import time; time.sleep(2)', 0.1),
                          (f'print("x" * {MAX_OUTPUT + 1})', 5)]:
        process = subprocess.Popen(['/usr/bin/python3', '-c', code], stdout=subprocess.PIPE)
        try:
            fail(_read, process, timeout)
        finally:
            process.kill()
            process.wait()
            process.stdout.close()


if __name__ == '__main__':
    if os.geteuid() != 0:
        raise SystemExit('requires root on a disposable runner')
    users()
    with tempfile.TemporaryDirectory(prefix='t4panel-git-history-') as name:
        root = Path(name)
        root.chmod(0o755)
        check_config(root)
        check_history(root)
        check_bounds()
    print('bounded history, hostile config, identity isolation, snapshots and read-only checks passed')
