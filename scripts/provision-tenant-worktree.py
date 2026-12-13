#!/usr/bin/env python3
"""Create a tenant's private, non-bare Git working tree on its assigned zone."""
import argparse
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import pwd
import shutil
import stat
import subprocess
import sys

from t4panel_backup_restore import publish_new
from t4panel_git_config import checked_bot
from t4panel_telegram_install_paths import private_root, trusted_ancestors


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def private(path):
    path.mkdir(mode=0o700, exist_ok=True)
    return private_root(path, 0)


def identity(bot):
    name = 't4b' + bot
    account = pwd.getpwnam(name)
    if (account.pw_uid == 0 or account.pw_gid == 0 or account.pw_dir != '/nonexistent'
            or account.pw_shell not in ('/sbin/nologin', '/usr/sbin/nologin')
            or os.getgrouplist(name, account.pw_gid) != [account.pw_gid]
            or any(user.pw_name != name and (user.pw_gid == account.pw_gid or user.pw_uid == account.pw_uid)
                   for user in pwd.getpwall())):
        raise ValueError('tenant needs a dedicated runtime identity')
    return account


def fingerprint(tree, account):
    info = tree.lstat()
    if not stat.S_ISDIR(info.st_mode) or (info.st_uid, info.st_gid) != (account.pw_uid, account.pw_gid):
        raise ValueError('unexpected tenant tree identity')
    return [info.st_dev, info.st_ino, info.st_uid, info.st_gid]


def create_stage(bot, stage, account):
    tree = stage / bot
    if tree.exists():
        # This location is inside a root-only directory and has never been published.
        shutil.rmtree(tree)
    tree.mkdir(mode=0o700)
    env = {'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent', 'GIT_CONFIG_NOSYSTEM': '1',
           'GIT_CONFIG_GLOBAL': '/dev/null', 'LC_ALL': 'C'}
    subprocess.run(['/usr/bin/git', 'init', '--quiet', '--initial-branch=main', '--template=', str(tree)],
                   env=env, check=True)
    helper = Path(__file__).with_name('provision-worktree-acl.sh')
    subprocess.run(['bash', str(helper), bot, account.pw_name, str(stage)], env=env, check=True)
    for folder, dirs, files in os.walk(tree, topdown=False):
        for name in files:
            path = Path(folder) / name
            os.chown(path, account.pw_uid, account.pw_gid)
            sync(path)
        os.chown(folder, account.pw_uid, account.pw_gid)
        sync(folder)
    return tree


def provision(bot, parent):
    checked_bot(bot)
    parent = Path(parent)
    trusted_ancestors(parent / 'tenant', 0)
    if (not parent.is_absolute() or parent != parent.resolve() or parent.stat().st_mode & 0o022):
        raise ValueError('worktree parent must be an absolute protected directory')
    account = identity(bot)
    state = private(parent / '.provision')
    stage = private(state / bot)
    dest, receipt = parent / bot, stage / 'identity.json'
    with ExitStack() as stack:
        lock = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX)
        if os.path.lexists(dest):
            if not receipt.exists() or json.loads(receipt.read_bytes()) != fingerprint(dest, account):
                raise ValueError('existing worktree is not the tree published by this operation')
            sync(parent)
            return False
        tree = stage / bot
        if receipt.exists():
            if not tree.exists() or json.loads(receipt.read_bytes()) != fingerprint(tree, account):
                raise ValueError('published worktree is missing; inspect before recreating')
        else:
            tree = create_stage(bot, stage, account)
            tmp = stage / 'identity.tmp'
            tmp.write_text(json.dumps(fingerprint(tree, account)))
            sync(tmp)
            os.replace(tmp, receipt)
        for directory in (stage, state, parent):
            sync(directory)
        publish_new(tree, dest)
        sync(parent)
        sync(stage)
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bot')
    parser.add_argument('--parent', type=Path, default=Path('/t4panel'))
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('run as root on the assigned zone')
    try:
        created = provision(args.bot, args.parent)
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f'Worktree provisioning failed: {error}')
    print(json.dumps({'botId': args.bot, 'created': created, 'path': str(args.parent / args.bot)}))


if __name__ == '__main__':
    main()
