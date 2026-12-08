#!/usr/bin/env python3
"""Exercise private file staging against synthetic unprivileged tenants."""
import importlib.util
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys

import test_pilot_php_editor as editor

SPEC = importlib.util.spec_from_file_location('tracked', Path(__file__).with_name('test-tracked-write-http.py'))
tracked = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tracked)


def provision(root):
    parent = root / 'provision'
    parent.mkdir(mode=0o755)
    helper = Path(__file__).with_name('provision-file-staging.sh')
    command = ['bash', str(helper), str(parent), 'nobody']
    for _ in range(2):
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    stage = parent / '.t4panel-agent-staging'
    owner = pwd.getpwnam('nobody')
    assert stage.stat().st_uid == owner.pw_uid and stage.stat().st_mode & 0o7777 == 0o700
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
    held = stage.with_name('held-stage')
    stage.rename(held)
    assert agent.save(b'before', b'missing') == 503
    stage.symlink_to(held, target_is_directory=True)
    assert agent.save(b'before', b'link') == 503
    stage.unlink()
    stage.mkdir(mode=0o700)
    assert agent.save(b'before', b'wrong-owner') == 503
    stage.rmdir()
    held.rename(stage)
    stage.chmod(0o777)
    assert agent.save(b'before', b'unsafe-mode') == 503
    stage.chmod(0o700)
    assert config.read_bytes() == b'before'


def exercise(binary, root):
    trees, tree, config = fixture(root)
    stage = trees / '.t4panel-agent-staging'
    agent = editor.Editor(binary, root, trees, tracked)
    try:
        reject_unsafe(agent, stage, config)
        decoy = tree / '.t4panel-save-decoy'
        decoy.symlink_to(config)
        denied = subprocess.run(['/usr/sbin/runuser', '-u', 'www-data', '--',
                                 '/usr/bin/python3', '-c', 'import os,sys; os.listdir(sys.argv[1])', str(stage)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert denied.returncode != 0
        assert agent.save(b'before', b'after') == 200
        assert config.read_bytes() == b'after' and decoy.is_symlink()
        assert not list(stage.iterdir())
        assert agent.save(b'before', b'stale') == 409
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
