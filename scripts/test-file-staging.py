#!/usr/bin/env python3
"""Exercise private file staging against synthetic unprivileged tenants."""
import importlib.util
import base64
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import time

import test_pilot_php_editor as editor
import test_file_staging_mounts as staging_mounts

SPEC = importlib.util.spec_from_file_location('tracked', Path(__file__).with_name('test-tracked-write-http.py'))
tracked = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tracked)


def provision(root):
    parent = root / 'provision'
    parent.mkdir(mode=0o755)
    subprocess.run(['setfacl', '-m', 'd:u:www-data:rwx', str(parent)], check=True)
    helper = Path(__file__).with_name('provision-file-staging.sh')
    command = ['bash', str(helper), str(parent), 'nobody']
    for _ in range(2):
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    stage = parent / '.t4panel-agent-staging'
    owner = pwd.getpwnam('nobody')
    assert stage.stat().st_uid == owner.pw_uid and stage.stat().st_mode & 0o7777 == 0o700
    assert b'default:' not in subprocess.check_output(['getfacl', '-cp', str(stage)])
    subprocess.run(['setfacl', '-m', 'd:u:www-data:rwx', str(stage)], check=True)
    assert subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0
    subprocess.run(['setfacl', '-k', str(stage)], check=True)
    stage.chmod(0o777)
    assert subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0
    assert stage.stat().st_mode & 0o7777 == 0o777
    stage.rmdir()
    stage.symlink_to(parent, target_is_directory=True)
    assert subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0
    stage.unlink()
    parent.chmod(0o777)
    assert subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0


def fixture(root):
    trees = root / 'trees'
    tree = trees / editor.BOT
    tree.mkdir(parents=True, mode=0o755)
    trees.chmod(0o755)
    config = tree / 'config.php'
    config.write_text('before')
    editor.permit(tree, config)
    return trees, tree, config


def reject_unsafe(agent, stage, config):
    stage.parent.chmod(0o777)
    check_readiness(agent, agent.grant, writable=False, unavailable=True)
    assert agent.save(b'before', b'unsafe-parent') == 503
    stage.parent.chmod(0o755)
    held = stage.with_name('held-stage')
    stage.rename(held)
    check_readiness(agent, agent.grant, writable=False, unavailable=True)
    assert agent.save(b'before', b'missing') == 503
    stage.symlink_to(held, target_is_directory=True)
    assert agent.save(b'before', b'link') == 503
    stage.unlink()
    stage.mkdir(mode=0o700)
    assert agent.save(b'before', b'wrong-owner') == 503
    stage.rmdir()
    held.rename(stage)
    stage.chmod(0o777)
    check_readiness(agent, agent.grant, writable=False, unavailable=True)
    assert agent.save(b'before', b'unsafe-mode') == 503
    action(agent, {'action': 'create', 'path': 'blocked'}, 503)
    stage.chmod(0o700)
    subprocess.run(['setfacl', '-m', 'd:u:www-data:rwx', str(stage)], check=True)
    assert agent.save(b'before', b'unsafe-default-acl') == 503
    subprocess.run(['setfacl', '-k', str(stage)], check=True)
    assert config.read_bytes() == b'before'
    check_readiness(agent, agent.grant, writable=True, unavailable=False)


def check_readiness(agent, grant, *, writable, unavailable):
    base = f'/v1/files/{editor.BOT}'
    for path in (base, base + '/config.php'):
        status, raw = agent.worktrees.call(agent.base, 'GET', path, grant)
        agent.worktrees.expect(status, 200, raw)
        data = json.loads(raw)
        if path == base:
            assert data['writable'] is writable
        else:
            assert data['text'] == 'before' and data['editable'] is writable
            assert data['editingUnavailable'] is unavailable


def action(agent, payload, expected=200):
    status, body = agent.worktrees.call(agent.base, 'POST', f'/v1/files/{editor.BOT}', agent.grant, payload)
    agent.worktrees.expect(status, expected, body)


def exercise_actions(agent, tree, stage):
    subprocess.run(['setfacl', '-m', 'd:u:nobody:rwx,d:u:www-data:rwx', str(tree)], check=True)
    code = 'import os,sys; fd=os.open(sys.argv[1], os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o660); os.close(fd)'
    subprocess.run(['/usr/sbin/runuser', '-u', 'nobody', '--', '/usr/bin/python3', '-c', code,
                    str(tree / 'expected')], check=True)
    action(agent, {'action': 'create', 'path': 'created'})
    created, expected = tree / 'created', tree / 'expected'
    assert created.stat().st_mode & 0o777 == expected.stat().st_mode & 0o777
    assert os.getxattr(created, 'system.posix_acl_access') == os.getxattr(expected, 'system.posix_acl_access')
    action(agent, {'action': 'mkdir', 'path': 'folder'})
    action(agent, {'action': 'upload', 'path': 'folder/data', 'data': base64.b64encode(b'payload').decode()})
    action(agent, {'action': 'mkdir', 'path': 'folder/nested'})
    action(agent, {'action': 'upload', 'path': 'folder/nested/data', 'data': base64.b64encode(b'nested').decode()})
    os.setxattr(tree / 'folder', 'user.t4panel-test', b'\x00folder\xff')
    os.setxattr(tree / 'folder/data', 'user.t4panel-test', b'\x00file\xff')
    os.setxattr(tree / 'folder/data', 'user.t4panel-empty', b'')
    os.setxattr(tree / 'folder/nested', 'user.t4panel-test', b'\x00nested\xff')
    (tree / 'folder/data').chmod(0o444)
    action(agent, {'action': 'copy', 'path': 'folder/data', 'destination': 'copied'})
    action(agent, {'action': 'copy_directory', 'path': 'folder', 'destination': 'folder-copy'})
    assert (tree / 'copied').read_bytes() == (tree / 'folder-copy/data').read_bytes() == b'payload'
    for path in (tree / 'copied', tree / 'folder-copy/data'):
        assert os.getxattr(path, 'user.t4panel-test') == b'\x00file\xff'
        assert os.getxattr(path, 'user.t4panel-empty') == b''
        assert path.stat().st_mode & 0o777 == 0o444
    assert os.getxattr(tree / 'folder-copy', 'user.t4panel-test') == b'\x00folder\xff'
    assert os.getxattr(tree / 'folder-copy/nested', 'user.t4panel-test') == b'\x00nested\xff'
    assert (tree / 'folder-copy/nested/data').read_bytes() == b'nested'
    action(agent, {'action': 'copy', 'path': 'folder/data', 'destination': 'copied'}, 409)
    (tree / 'folder/link').symlink_to('/etc/passwd')
    action(agent, {'action': 'copy_directory', 'path': 'folder', 'destination': 'unsafe-copy'}, 503)
    assert not (tree / 'unsafe-copy').exists()
    (tree / 'folder/link').unlink()
    peer = '8973044179'
    status, body = agent.worktrees.call(agent.base, 'POST', f'/v1/files/{peer}', agent.grant,
                                        {'action': 'create', 'path': 'blocked'})
    agent.worktrees.expect(status, 401, body)
    staging_mounts.assert_idle(stage)
    held = stage.with_name('held-stage')
    stage.rename(held)
    try:
        action(agent, {'action': 'create', 'path': 'blocked'}, 503)
        action(agent, {'action': 'copy', 'path': 'folder/data', 'destination': 'blocked'}, 503)
        action(agent, {'action': 'copy_directory', 'path': 'folder', 'destination': 'blocked'}, 503)
        assert not (tree / 'blocked').exists()
    finally:
        held.rename(stage)


def exercise(binary, root):
    trees, tree, config = fixture(root)
    stage = trees / '.t4panel-agent-staging'
    agent = editor.Editor(binary, root, trees, tracked)
    try:
        check_readiness(agent, agent.grant, writable=True, unavailable=False)
        assert not list(stage.iterdir()), 'file reads must not create staging instances'
        stale = stage / ('.t4panel-run-v1-9-' + '0' * 32 + '-' + '0' * 16)
        stale.mkdir(mode=0o700)
        owner = pwd.getpwnam('nobody')
        os.chown(stale, owner.pw_uid, owner.pw_gid)
        (stale / 'partial').write_text('uncommitted')
        check_readiness(agent, agent.grant, writable=True, unavailable=False)
        assert (stale / 'partial').read_text() == 'uncommitted'
        expires = int(time.time()) + 25
        read_grant = agent.worktrees.token(f'v1:{editor.BOT}:{tracked.ZONE}:files:{expires}', tracked.KEY)
        check_readiness(agent, read_grant, writable=False, unavailable=False)
        reject_unsafe(agent, stage, config)
        decoy = tree / '.t4panel-stage-decoy'
        decoy.symlink_to(config)
        denied = subprocess.run(['/usr/sbin/runuser', '-u', 'www-data', '--',
                                 '/usr/bin/python3', '-c', 'import os,sys; os.listdir(sys.argv[1])', str(stage)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert denied.returncode != 0
        assert agent.save(b'before', b'after') == 200
        assert not stale.exists(), 'a staged mutation should reclaim the abandoned instance'
        assert config.read_bytes() == b'after' and decoy.is_symlink()
        staging_mounts.assert_idle(stage)
        assert agent.save(b'before', b'stale') == 409
        exercise_actions(agent, tree, stage)
    finally:
        agent.close()


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 2:
        raise SystemExit('requires a disposable root CI runner and agent binary')
    binary = Path(sys.argv[1]).resolve()
    root = Path('/var/lib') / f't4panel-file-staging-ci-{os.getpid()}'
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    try:
        candidate = root / 't4panel-agent'
        shutil.copyfile(binary, candidate)
        candidate.chmod(0o755)
        provision(root)
        exercise(candidate, root)
    finally:
        shutil.rmtree(root)
    print('private staging denies tenant access and unsafe configurations; saves remain isolated')


if __name__ == '__main__':
    main()
