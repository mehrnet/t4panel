#!/usr/bin/env python3
"""Pin a literal test-bot PHP database config without executing tenant code."""
import hashlib
import hmac
import os
from pathlib import Path
import pwd
import stat
import subprocess

import t4panel_pilot_php_config as config
from t4panel_database_registry_writer import directory
from t4panel_lifecycle import checked_bot


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def trusted_file(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('tool path must be absolute')
    path = path.resolve(strict=True)
    parent = directory(path.parent, 0)
    try:
        info = path.stat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
                or not 0 < info.st_size <= 128 * 1024 * 1024):
            raise ValueError('unsafe runtime config tool')
        return path, stamp(info)
    finally:
        os.close(parent)


def read_config(parent, bot, owner):
    base = directory(parent, 0)
    try:
        tree = os.open(bot, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=base)
        try:
            tree_info, live_tree = os.fstat(tree), os.stat(bot, dir_fd=base, follow_symlinks=False)
            if (tree_info.st_uid != owner or tree_info.st_mode & 0o002
                    or tree_info.st_dev != os.fstat(base).st_dev
                    or (tree_info.st_dev, tree_info.st_ino) != (live_tree.st_dev, live_tree.st_ino)):
                raise ValueError('unsafe runtime worktree')
            fd = os.open('config.php', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=tree)
            try:
                before = os.fstat(fd)
                if (not stat.S_ISREG(before.st_mode) or before.st_uid != owner or before.st_nlink != 1
                        or before.st_mode & 0o002 or before.st_dev != tree_info.st_dev
                        or not 0 < before.st_size <= config.MAX_BYTES):
                    raise ValueError('unsafe runtime config')
                with os.fdopen(fd, 'rb', closefd=False) as source:
                    content = source.read(config.MAX_BYTES + 1)
                current = os.stat('config.php', dir_fd=tree, follow_symlinks=False)
                final_tree = os.stat(bot, dir_fd=base, follow_symlinks=False)
                final_base = Path(parent).lstat()
                if (len(content) != before.st_size or stamp(before) != stamp(os.fstat(fd))
                        or stamp(before) != stamp(current)
                        or (tree_info.st_dev, tree_info.st_ino) != (final_tree.st_dev, final_tree.st_ino)
                        or (os.fstat(base).st_dev, os.fstat(base).st_ino) != (final_base.st_dev, final_base.st_ino)):
                    raise ValueError('runtime config changed while reading')
                return content, (tree_info.st_dev, tree_info.st_ino), stamp(before)
            finally:
                os.close(fd)
        finally:
            os.close(tree)
    finally:
        os.close(base)


def literal(content, field):
    start, end = field['start'], field['end']
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(content):
        raise ValueError('invalid runtime config token')
    value = content[start:end]
    if len(value) < 3 or value[0] not in (34, 39) or value[0] != value[-1]:
        raise ValueError('invalid runtime config literal')
    return value[1:-1]


def tokenizer_extension(php, supplied):
    code = 'echo function_exists("token_get_all") ? "builtin" : ini_get("extension_dir");'
    probe = subprocess.run([str(php), '-n', '-r', code], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=5, check=False, cwd='/', env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    if probe.returncode or len(probe.stdout) > 1024:
        raise ValueError('PHP tokenizer is unavailable')
    try:
        value = probe.stdout.decode('ascii')
    except UnicodeDecodeError:
        raise ValueError('invalid PHP extension directory') from None
    if value == 'builtin':
        if supplied is not None:
            raise ValueError('built-in PHP tokenizer does not use a module')
        return None, None
    if not value.startswith('/') or '\0' in value:
        raise ValueError('invalid PHP extension directory')
    path = Path(supplied) if supplied is not None else Path(value) / 'tokenizer.so'
    return trusted_file(path)


class BoundRuntime:
    def __init__(self, bot, parent, php, socket, database, accounts, tokenizer=None):
        checked_bot(bot)
        self.bot, self.parent, self.socket, self.database = bot, Path(parent), str(socket), database
        if not self.parent.is_absolute() or os.path.realpath(self.parent) != str(self.parent):
            raise ValueError('unsafe runtime worktree parent')
        entries = [row for row in accounts if row.get('purpose') == 'runtime']
        if len(entries) != 1 or not isinstance(entries[0].get('username'), str) \
                or not isinstance(entries[0].get('password'), str):
            raise ValueError('invalid runtime account identity')
        self.user, self.password = entries[0]['username'], entries[0]['password']
        self.users = frozenset(row['username'] for row in accounts)
        self.owner = pwd.getpwnam('t4b' + bot).pw_uid
        if self.owner <= 0:
            raise ValueError('runtime worktree requires an unprivileged owner')
        self.php, self.php_stamp = trusted_file(php)
        self.tokenizer, self.tokenizer_stamp = trusted_file(config.TOKENIZER)
        if Path(config.TOKENIZER) != self.tokenizer:
            raise ValueError('tokenizer path must be canonical')
        self.extension, self.extension_stamp = tokenizer_extension(self.php, tokenizer)
        self.snapshot = self.inspect()

    def inspect(self):
        if pwd.getpwnam('t4b' + self.bot).pw_uid != self.owner:
            raise ValueError('runtime worktree owner changed')
        if trusted_file(self.php) != (self.php, self.php_stamp) or \
                trusted_file(self.tokenizer) != (self.tokenizer, self.tokenizer_stamp):
            raise ValueError('runtime config tool changed')
        if self.extension is not None and trusted_file(self.extension) != (self.extension, self.extension_stamp):
            raise ValueError('runtime tokenizer extension changed')
        content, tree, file_stamp = read_config(self.parent, self.bot, self.owner)
        fields = config.tokenize(content, php=str(self.php),
                                 tokenizer=str(self.extension) if self.extension is not None else None)
        if (fields['$dbhost']['value'] != 'localhost' or fields['$dbname']['value'] != self.database
                or not hmac.compare_digest(literal(content, fields['$usernamedb']), self.user.encode('ascii'))
                or not hmac.compare_digest(literal(content, fields['$passworddb']), self.password.encode('ascii'))):
            raise ValueError('runtime database config does not match the fence')
        after, after_tree, after_stamp = read_config(self.parent, self.bot, self.owner)
        if content != after or tree != after_tree or file_stamp != after_stamp:
            raise ValueError('runtime config changed during inspection')
        if trusted_file(self.php) != (self.php, self.php_stamp) or \
                trusted_file(self.tokenizer) != (self.tokenizer, self.tokenizer_stamp):
            raise ValueError('runtime config tool changed')
        if self.extension is not None and trusted_file(self.extension) != (self.extension, self.extension_stamp):
            raise ValueError('runtime tokenizer extension changed')
        return tree, file_stamp, hashlib.sha256(content).digest()

    def verify(self):
        if self.inspect() != self.snapshot:
            raise ValueError('runtime database config changed')
