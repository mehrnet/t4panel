#!/usr/bin/env python3
"""Read bounded commit summaries without changing a bot's live worktree."""
import os
import re

from t4panel_git_config import identity, load, open_git
from t4panel_git_exec import run

HASH = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z', re.ASCII)
CURSOR = re.compile(r'((?:[0-9a-f]{40}|[0-9a-f]{64})):(0|[1-9][0-9]{0,5})\Z', re.ASCII)
LIMIT, MAX_OFFSET = 50, 100_000


def _cursor(value):
    if value is None:
        return None, 0
    match = CURSOR.fullmatch(value) if isinstance(value, str) else None
    if match is None or int(match.group(2)) > MAX_OFFSET:
        raise ValueError('invalid Git history cursor')
    return match.group(1), int(match.group(2))


def _head(git, account):
    status, content = run(git, account, ['rev-parse', '--verify', '--quiet', 'HEAD^{commit}'])
    if status == 1:
        return None
    value = content.decode('ascii').strip()
    if status != 0 or not HASH.fullmatch(value):
        raise ValueError('Git HEAD is unavailable')
    return value


def _entries(content):
    values = content.decode('utf-8').split('\0')
    if values and values[-1] == '':
        values.pop()
    if len(values) % 4:
        raise ValueError('invalid Git history response')
    result = []
    for index in range(0, len(values), 4):
        commit, timestamp, author, subject = values[index:index + 4]
        if (not HASH.fullmatch(commit) or not timestamp.isascii() or not timestamp.isdigit()
                or int(timestamp) > 8640000000 or len(author) > 256 or len(subject) > 1024):
            raise ValueError('unsupported Git commit metadata')
        result.append({'id': commit, 'committedAt': int(timestamp), 'author': author, 'subject': subject})
    if len(result) > LIMIT + 1:
        raise ValueError('too many Git commits')
    return result


def _page(bot, snapshot, offset, entries):
    has_more = len(entries) > LIMIT
    truncated = has_more and offset + LIMIT > MAX_OFFSET
    next_cursor = f'{snapshot}:{offset + LIMIT}' if has_more and not truncated else None
    return {'botId': bot, 'state': 'ready', 'commits': entries[:LIMIT],
            'nextCursor': next_cursor, 'truncated': truncated}


def history(bot, cursor=None, *, config=None):
    if os.geteuid() != 0:
        raise PermissionError('Git history control requires root')
    settings = load() if config is None else config
    account = identity(bot, settings['bots'])
    snapshot, offset = _cursor(cursor)
    git = open_git(settings['worktreeRoot'], bot)
    if git is None:
        return {'botId': bot, 'state': 'not_repository', 'commits': [], 'nextCursor': None, 'truncated': False}
    try:
        snapshot = snapshot or _head(git, account)
        if snapshot is None:
            return {'botId': bot, 'state': 'no_head', 'commits': [], 'nextCursor': None, 'truncated': False}
        status, content = run(git, account, ['log', '-z', '--no-color', '--no-notes', '--no-show-signature',
            '--format=%H%x00%ct%x00%an%x00%s', f'--skip={offset}', f'--max-count={LIMIT + 1}', snapshot])
        if status != 0:
            raise ValueError('Git history is unavailable')
        entries = _entries(content)
        return _page(bot, snapshot, offset, entries)
    finally:
        os.close(git)
