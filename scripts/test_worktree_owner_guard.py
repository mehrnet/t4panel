"""Ownership fixtures for the restricted agent worktree test."""
import os
from pathlib import Path
import pwd
import subprocess


def make_stage(parent, user=None):
    stage = parent / '.t4panel-agent-staging'
    stage.mkdir(mode=0o700)
    stage.chmod(0o700)
    if user is not None:
        owner = pwd.getpwnam(user)
        os.chown(stage, owner.pw_uid, owner.pw_gid)
    return stage


def provision_worktree(parent, bot, runtime):
    helper = Path(__file__).with_name('provision-worktree-acl.sh')
    subprocess.run(['bash', str(helper), bot, runtime, str(parent)], check=True)


def prepare(tree, agent_user):
    owner = pwd.getpwnam(agent_user)
    os.chown(tree / 'same.txt', owner.pw_uid, owner.pw_gid)
    (tree / 'root-owned.txt').write_text('protected')


def exercise(parent, bot, grant, base, call, expect):
    path = parent / bot / 'root-owned.txt'
    before = path.stat()
    status, raw = call(base, 'PUT', f'/v1/files/{bot}/root-owned.txt', grant,
                       {'expected': 'protected', 'text': 'changed'})
    expect(status, 403, raw)
    after = path.stat()
    assert (after.st_ino, after.st_uid, after.st_gid) == (before.st_ino, before.st_uid, before.st_gid)
    assert path.read_text() == 'protected' and not list(path.parent.glob('.t4panel-save-*'))
