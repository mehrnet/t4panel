#!/usr/bin/env python3
"""Read one bounded text file from an exact commit under the bot identity."""
import base64
import os
import unicodedata

from t4panel_git_config import identity, load, open_git
from t4panel_git_exec import run
from t4panel_git_history import HASH

MAX_BYTES = 64 * 1024


def valid_path(path):
    return (isinstance(path, str) and 0 < len(path.encode('utf-8')) <= 4096
            and all(unicodedata.category(char) != 'Cc' for char in path)
            and all(part not in ('', '.', '..') for part in path.split('/')))


def read(git, account, arguments):
    status, content = run(git, account, ['cat-file', *arguments], no_children=True)
    if status != 0:
        raise ValueError('Git file preview is unavailable')
    return content


def preview(bot, commit, path, *, config=None):
    if os.geteuid() != 0:
        raise PermissionError('Git file preview requires root')
    if not isinstance(commit, str) or not HASH.fullmatch(commit) or not valid_path(path):
        raise ValueError('invalid Git file preview selection')
    settings = load() if config is None else config
    account = identity(bot, settings['bots'])
    git = open_git(settings['worktreeRoot'], bot)
    if git is None:
        raise ValueError('Git repository is unavailable')
    try:
        if read(git, account, ['-t', commit]) != b'commit\n':
            raise ValueError('Git object is not a commit')
        object_name = commit + ':' + path
        size = read(git, account, ['-s', object_name]).strip()
        if not size.isascii() or not size.isdigit():
            raise ValueError('invalid Git file size')
        result = {'botId': bot, 'commit': commit, 'path': path}
        if int(size) > MAX_BYTES:
            return {**result, 'state': 'too_large', 'content': None}
        content = read(git, account, ['blob', object_name])
        if len(content) != int(size):
            raise ValueError('Git file changed during preview')
        try:
            if b'\0' in content:
                raise UnicodeError('binary')
            content.decode('utf-8')
        except UnicodeError:
            return {**result, 'state': 'binary', 'content': None}
        return {**result, 'state': 'ready', 'content': base64.b64encode(content).decode('ascii')}
    finally:
        os.close(git)
