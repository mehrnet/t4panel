#!/usr/bin/env python3
"""Read and tokenize the approved pilot config without executing tenant PHP."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

from t4panel_database_registry_writer import directory

BOT = '8863203143'
MAX_BYTES = 1024 * 1024
TOKENIZER = Path(__file__).with_name('t4panel-pilot-config-tokens.php')


def open_config(root, owner):
    root = Path(root)
    base = directory(root, 0)
    try:
        tree = os.open(BOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=base)
        try:
            tree_info = os.fstat(tree)
            current = os.stat(BOT, dir_fd=base, follow_symlinks=False)
            if (tree_info.st_uid != 0 or tree_info.st_gid != 0 or tree_info.st_mode & 0o002
                    or (tree_info.st_dev, tree_info.st_ino) != (current.st_dev, current.st_ino)):
                raise ValueError('unsafe pilot tree')
            descriptor = os.open('config.php', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                                 dir_fd=tree)
            try:
                info = os.fstat(descriptor)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                        or info.st_mode & 0o002 or not 0 < info.st_size <= MAX_BYTES):
                    raise ValueError('unsafe pilot config')
                with os.fdopen(descriptor, 'rb', closefd=False) as source:
                    content = source.read(MAX_BYTES + 1)
                after = os.fstat(descriptor)
                live = os.stat('config.php', dir_fd=tree, follow_symlinks=False)
                stamp = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
                if len(content) != info.st_size or stamp(info) != stamp(after) or stamp(info) != stamp(live):
                    raise ValueError('pilot config changed while reading')
                return content, (tree_info.st_dev, tree_info.st_ino), stamp(info)
            finally:
                os.close(descriptor)
        finally:
            os.close(tree)
    finally:
        os.close(base)


def tokenize(content, php='/usr/bin/php', tokenizer=None):
    if not isinstance(content, bytes) or not 0 < len(content) <= MAX_BYTES:
        raise ValueError('invalid pilot config content')
    environment = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}
    probe = subprocess.run([php, '-n', '-r', 'exit(function_exists("token_get_all") ? 0 : 1);'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
                           cwd='/', env=environment)
    if probe.returncode not in (0, 1):
        raise ValueError('PHP tokenizer is unavailable')
    if tokenizer is not None and (not isinstance(tokenizer, str) or not Path(tokenizer).is_absolute()):
        raise ValueError('invalid tokenizer path')
    options = [] if probe.returncode == 0 else ['-d', 'extension=' + (tokenizer or 'tokenizer')]
    result = subprocess.run([php, '-n', *options, str(TOKENIZER)], input=content, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=5, check=False, cwd='/', env=environment)
    if result.returncode or len(result.stdout) > 8192:
        raise ValueError('pilot config cannot be safely interpreted')
    fields = json.loads(result.stdout)
    if set(fields) != {'$dbhost', '$dbname', '$usernamedb', '$passworddb'}:
        raise ValueError('pilot config is incomplete')
    return fields


def inspect(root, owner, php='/usr/bin/php', tokenizer=None):
    content, tree, stamp = open_config(root, owner)
    fields = tokenize(content, php, tokenizer)
    return {'sha256': hashlib.sha256(content).hexdigest(), 'tree': tree, 'stamp': stamp, 'fields': fields}
