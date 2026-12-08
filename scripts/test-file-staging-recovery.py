#!/usr/bin/env python3
"""Exercise crash recovery with concurrent disposable agent processes."""
import importlib.util
import os
from pathlib import Path
import pwd
import shutil
import signal
import sys
import time

import test_pilot_php_editor as editor

SPEC = importlib.util.spec_from_file_location('tracked', Path(__file__).with_name('test-tracked-write-http.py'))
tracked = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tracked)


def open_editor(binary, root, trees, name, create_stage=False):
    client = root / name
    client.mkdir(mode=0o755)
    client.chmod(0o755)
    return editor.Editor(binary, client, trees, tracked, create_stage=create_stage)


def initialize(agent):
    status, body = agent.worktrees.call(agent.base, 'GET', agent.path, agent.grant)
    agent.worktrees.expect(status, 200, body)
    assert agent.save(b'before', b'before') == 200


def instance(stage, previous):
    fresh = set(stage.iterdir()) - previous
    assert len(fresh) == 1
    result = fresh.pop()
    assert result.name.startswith('.t4panel-run-v1-') and result.is_dir() and not result.is_symlink()
    return result


def prepare(root):
    trees = root / 'trees'
    tree = trees / editor.BOT
    tree.mkdir(parents=True, mode=0o755)
    trees.chmod(0o755)
    config = tree / 'config.php'
    config.write_text('before')
    editor.permit(tree, config)
    return trees, config


def add_oversized_instance(stage):
    path = stage / ('.t4panel-run-v1-9-' + '0' * 32 + '-' + '0' * 16)
    path.mkdir(mode=0o700)
    user = pwd.getpwnam('nobody')
    os.chown(path, user.pw_uid, user.pw_gid)
    for index in range(1030):
        (path / f'{index:04}').touch()
    return path


def add_deep_instance(stage):
    root = stage / ('.t4panel-run-v1-8-' + '0' * 32 + '-' + '0' * 16)
    user = pwd.getpwnam('nobody')
    root.mkdir(mode=0o700)
    os.chown(root, user.pw_uid, user.pw_gid)
    current = root
    for index in range(65):
        current = current / f'd{index}'
        current.mkdir(mode=0o700)
        os.chown(current, user.pw_uid, user.pw_gid)
    (current / 'data').touch()
    return root


def verify_result(agent, config, sentinel, fake, legacy):
    assert fake.is_symlink() and legacy.read_text() == 'legacy'
    assert (sentinel / 'protected').read_text() == 'outside'
    assert agent.save(b'before', b'after') == 200 and config.read_bytes() == b'after'
    status, body = agent.worktrees.call(agent.base, 'PUT', '/v1/files/8973044179/config.php', agent.grant,
                                        {'expected': 'before', 'text': 'unsafe'})
    agent.worktrees.expect(status, 401, body)


def exercise(binary, root):
    trees, config = prepare(root)
    stage = trees / '.t4panel-agent-staging'
    first = open_editor(binary, root, trees, 'first', create_stage=True)
    agents = [first]
    try:
        initialize(first)
        original = instance(stage, set())
        sentinel = root / 'sentinel'
        sentinel.mkdir(mode=0o755)
        (sentinel / 'protected').write_text('outside')
        (original / 'link').symlink_to(sentinel, target_is_directory=True)
        (original / 'partial').write_text('uncommitted')
        before = set(stage.iterdir())
        second = open_editor(binary, root, trees, 'second')
        agents.append(second)
        initialize(second)
        active = instance(stage, before)
        (active / 'partial').write_text('still active')
        assert (original / 'partial').exists()
        legacy = stage / '.t4panel-stage-123-456'
        legacy.write_text('legacy')
        fake = stage / ('.t4panel-run-v1-1-' + '1' * 32 + '-' + '1' * 16)
        fake.symlink_to(sentinel, target_is_directory=True)
        oversized = add_oversized_instance(stage)
        os.killpg(first.process.pid, signal.SIGKILL)
        first.process.wait(timeout=5)
        first.close()
        agents.remove(first)
        time.sleep(.2)
        third = open_editor(binary, root, trees, 'third')
        agents.append(third)
        initialize(third)
        assert (active / 'partial').read_text() == 'still active'
        assert oversized.exists() and 6 <= len(list(oversized.iterdir())) < 1030
        fourth = open_editor(binary, root, trees, 'fourth')
        agents.append(fourth)
        initialize(fourth)
        assert not original.exists() and not oversized.exists() and (active / 'partial').exists()
        deep = add_deep_instance(stage)
        fifth = open_editor(binary, root, trees, 'fifth')
        agents.append(fifth)
        initialize(fifth)
        assert not deep.exists() and (active / 'partial').exists()
        verify_result(third, config, sentinel, fake, legacy)
    finally:
        for agent in reversed(agents):
            agent.close()


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 2:
        raise SystemExit('requires a disposable root CI runner and agent binary')
    root = Path('/var/lib') / f't4panel-staging-recovery-ci-{os.getpid()}'
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    try:
        binary = root / 't4panel-agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        exercise(binary, root)
    finally:
        shutil.rmtree(root)
    print('stale staging recovered within budget; active peers and outside paths preserved')


if __name__ == '__main__':
    main()
