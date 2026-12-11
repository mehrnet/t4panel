#!/usr/bin/env python3
"""Load a bounded, root-owned Git history identity mapping."""
import json
import os
from pathlib import Path
import grp
import pwd
import re
import stat

from t4panel_webhook_config import unique_fields

CONFIG = Path('/etc/t4panel/git-history.json')
USER = re.compile(r'[a-z_][a-z0-9_-]{0,31}\Z', re.ASCII)
BOT = re.compile(r'[1-9][0-9]{0,19}\Z', re.ASCII)
MAX_BYTES = 256 * 1024
MAX_BOTS = 2048


def checked_bot(bot):
    if not isinstance(bot, str) or BOT.fullmatch(bot) is None:
        raise ValueError('invalid Git history bot ID')
    return bot


def load(path=CONFIG):
    path = Path(path)
    if not path.is_absolute() or os.path.realpath(path.parent) != str(path.parent):
        raise ValueError('unsafe Git history configuration path')
    for parent in (path.parent, *path.parent.parents):
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
                or (info.st_mode & 0o022 and (parent == path.parent or not info.st_mode & stat.S_ISVTX))):
            raise ValueError('unsafe Git history configuration directory')
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                             dir_fd=directory)
    finally:
        os.close(directory)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_BYTES):
            raise ValueError('unsafe Git history configuration')
        with os.fdopen(descriptor, 'rb', closefd=False) as source:
            raw = source.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('Git history configuration exceeds its size limit')
        data = json.loads(raw, object_pairs_hook=unique_fields)
    finally:
        os.close(descriptor)
    if (not isinstance(data, dict) or set(data) != {'schema', 'worktreeRoot', 'bots'}
            or type(data['schema']) is not int or data['schema'] != 1
            or data['worktreeRoot'] != '/t4panel' or not isinstance(data['bots'], dict)
            or not 1 <= len(data['bots']) <= MAX_BOTS):
        raise ValueError('invalid Git history configuration')
    for bot, user in data['bots'].items():
        checked_bot(bot)
        if not isinstance(user, str) or not USER.fullmatch(user):
            raise ValueError('invalid Git runtime identity')
        allowed = {'t4b' + bot}
        if bot == '8863203143':
            allowed.add('t4pilot886320')
        if user not in allowed:
            raise ValueError('Git identity is not dedicated to this bot')
    if len(set(data['bots'].values())) != len(data['bots']):
        raise ValueError('Git runtime identities must be distinct')
    return data


def identity(bot, bindings):
    checked_bot(bot)
    name = bindings.get(bot)
    if name is None:
        raise ValueError('Git history is not configured for this bot')
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        raise ValueError('Git runtime identity is unavailable') from None
    agent = pwd.getpwnam('t4panel-agent')
    if (account.pw_uid == 0 or account.pw_gid == 0 or account.pw_uid == agent.pw_uid
            or account.pw_gid == agent.pw_gid):
        raise ValueError('unsafe Git runtime identity')
    accounts = pwd.getpwall()
    if (sum(entry.pw_uid == account.pw_uid for entry in accounts) != 1
            or sum(entry.pw_gid == account.pw_gid for entry in accounts) != 1):
        raise ValueError('Git runtime identity does not have a dedicated UID and primary group')
    groups = [entry for entry in grp.getgrall() if entry.gr_gid == account.pw_gid]
    if len(groups) != 1:
        raise ValueError('Git runtime group has an ambiguous GID')
    if set(groups[0].gr_mem) - {name, 't4panel-agent'}:
        raise ValueError('Git runtime group has unexpected members')
    for other, username in bindings.items():
        try:
            peer = pwd.getpwnam(username)
        except KeyError:
            continue
        if other != bot and (peer.pw_uid == account.pw_uid or peer.pw_gid == account.pw_gid):
            raise ValueError('Git runtime identities and groups are not isolated')
    return account


def open_repository(root, bot):
    checked_bot(bot)
    root = Path(root)
    if not root.is_absolute() or os.path.realpath(root) != str(root):
        raise ValueError('invalid worktree parent')
    parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(parent)
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('unsafe worktree parent')
        tree = os.open(bot, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
        try:
            tree_info = os.fstat(tree)
            if tree_info.st_dev != info.st_dev or tree_info.st_mode & 0o002:
                raise ValueError('unsafe bot worktree')
            try:
                git = os.open('.git', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=tree)
            except FileNotFoundError:
                os.close(tree)
                return None, None
            git_info = os.fstat(git)
            if git_info.st_dev != info.st_dev or git_info.st_mode & 0o002:
                os.close(git)
                raise ValueError('unsafe Git directory')
            return tree, git
        except BaseException:
            os.close(tree)
            raise
    finally:
        os.close(parent)


def open_git(root, bot):
    tree, git = open_repository(root, bot)
    if tree is not None:
        os.close(tree)
    return git
