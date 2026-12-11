#!/usr/bin/env python3
"""Read bounded working-tree changes without writing the Git index."""
import json
import os

from t4panel_git_config import identity, load, open_repository
from t4panel_git_exec import run

MAX_ENTRIES = 500
MAX_JSON_BYTES = 110 * 1024
CODES = set(' MADRCUT')


def parse(content):
    if content and not content.endswith(b'\0'):
        raise ValueError('incomplete Git status response')
    result, size, truncated = [], 0, False
    for item in content.split(b'\0')[:-1]:
        if len(item) < 4 or item[2:3] != b' ':
            raise ValueError('invalid Git status entry')
        pair = item[:2].decode('ascii')
        if pair != '??' and (any(code not in CODES for code in pair) or pair == '  '):
            raise ValueError('unsupported Git status entry')
        path = item[3:].decode('utf-8')
        if (not path or path.startswith('/') or len(item[3:]) > 4096
                or any(part in ('', '.', '..') for part in path.rstrip('/').split('/'))):
            raise ValueError('invalid Git status path')
        entry = {'path': path, 'index': pair[0], 'worktree': pair[1]}
        encoded = json.dumps(entry, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if len(result) >= MAX_ENTRIES or size + len(encoded) + 1 > MAX_JSON_BYTES:
            truncated = True
            break
        result.append(entry)
        size += len(encoded) + 1
    return result, truncated


def changes(bot, *, config=None):
    if os.geteuid() != 0:
        raise PermissionError('Git status control requires root')
    settings = load() if config is None else config
    account = identity(bot, settings['bots'])
    tree, git = open_repository(settings['worktreeRoot'], bot)
    if git is None:
        return {'botId': bot, 'state': 'not_repository', 'changes': [], 'truncated': False}
    try:
        code, content = run(git, account, ['status', '--porcelain=v1', '-z',
                                           '--untracked-files=normal', '--no-renames'], tree=tree, no_children=True)
        if code != 0:
            raise ValueError('Git status is unavailable')
        entries, truncated = parse(content)
        return {'botId': bot, 'state': 'ready', 'changes': entries, 'truncated': truncated}
    finally:
        os.close(git)
        os.close(tree)
