"""Verify split systemd bind mounts cannot be used for atomic staging."""
from pathlib import Path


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
    assert not (tree / 'blocked').exists() and not list(stage.iterdir())
