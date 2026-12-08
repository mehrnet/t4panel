"""Verify split systemd bind mounts cannot be used for atomic staging."""
import json
import os
from pathlib import Path
import subprocess


def assert_idle(stage):
    for instance in stage.iterdir():
        assert instance.name.startswith('.t4panel-run-v1-')
        assert not instance.is_symlink() and instance.is_dir() and not list(instance.iterdir())


def verify(base, trees, pid, worktrees, tracked, bot):
    stage = trees / '.t4panel-agent-staging'
    tree = trees / bot
    assert stage.stat().st_dev == tree.stat().st_dev
    mounts = {}
    for line in Path(f'/proc/{pid}/mountinfo').read_text().splitlines():
        fields = line.split()
        if fields[4] in (str(stage), str(tree)):
            mounts[fields[4]] = fields[0]
    assert set(mounts) == {str(stage), str(tree)} and mounts[str(stage)] != mounts[str(tree)]
    grant = tracked.grant(bot)
    path = f'/v1/files/{bot}/config.php'
    status, body = worktrees.call(base, 'GET', path, grant)
    worktrees.expect(status, 404, body)
    status, body = worktrees.call(base, 'PUT', path, grant, {'expected': 'changed', 'text': 'unsafe'})
    worktrees.expect(status, 503, body)
    status, body = worktrees.call(base, 'POST', f'/v1/files/{bot}', grant,
                                  {'action': 'create', 'path': 'blocked'})
    worktrees.expect(status, 503, body)
    assert (tree / 'config.php').read_text() == 'changed'
    assert not (tree / 'blocked').exists()
    assert_idle(stage)


def verify_mixed(binary, root, trees, snapshot, start, command, worktrees, tracked, bot):
    """Test a common parent added alongside an existing per-bot writable path."""
    unit = f't4panel-file-owner-mixed-{os.getpid()}'
    state = command('systemctl', 'show', unit, '--property=LoadState', '--value').stdout.strip()
    if state != b'not-found':
        raise RuntimeError('mixed-mount fixture unit already exists')
    tree = trees / bot
    stage = trees / '.t4panel-agent-staging'
    try:
        base = start(binary, root, trees, snapshot, unit, mixed=True)
        pid = int(command('systemctl', 'show', unit, '--property=MainPID', '--value').stdout.strip())
        mounts = {line.split()[4] for line in Path(f'/proc/{pid}/mountinfo').read_text().splitlines()}
        grant = tracked.grant(bot)
        path = f'/v1/files/{bot}/config.php'
        status, body = worktrees.call(base, 'GET', path, grant)
        if str(tree) in mounts:
            worktrees.expect(status, 404, body)
            status, body = worktrees.call(base, 'PUT', path, grant, {'expected': 'changed', 'text': 'unsafe'})
            worktrees.expect(status, 503, body)
            assert (tree / 'config.php').read_text() == 'changed'
            print('mixed writable paths retained a child mount; agent safely refused access')
        else:
            worktrees.expect(status, 200, body)
            preview = json.loads(body)
            assert preview['text'] == 'changed' and preview['editable'] is True
            status, body = worktrees.call(base, 'PUT', path, grant, {'expected': 'changed', 'text': 'mixed'})
            worktrees.expect(status, 200, body)
            assert (tree / 'config.php').read_text() == 'mixed'
            print('mixed writable paths shared one mount; staged save succeeded')
        status, body = worktrees.call(base, 'PUT', f'/v1/files/{tracked.PEER}/config.php', grant,
                                      {'expected': 'peer-changed', 'text': 'unsafe'})
        worktrees.expect(status, 401, body)
        assert_idle(stage)
    finally:
        subprocess.run(['systemctl', 'stop', unit], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=15, check=False)
