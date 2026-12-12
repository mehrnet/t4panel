#!/usr/bin/env python3
"""Bounded, fixed-entry framing for authenticated test-bot backup sets."""
import os
from pathlib import Path
import struct

from t4panel_backup_capacity import ARCHIVE_LIMIT, INBOX_LIMIT
from t4panel_backup_transfer_auth import _file, _signature
from t4panel_lifecycle import checked_bot
from t4panel_live_journal_format import MAX_BYTES as JOURNAL_LIMIT
from t4panel_session_backup_format import MAX_BYTES as SESSION_LIMIT
from t4panel_telegram_install_paths import DIR, private_root

MAGIC = b't4panel-sealed-backup-v1\n'
MAGIC_JOURNAL = b't4panel-sealed-backup-v2\n'
MAGIC_SESSION = b't4panel-sealed-backup-v3\n'
MAX_FRAME = ARCHIVE_LIMIT + INBOX_LIMIT + JOURNAL_LIMIT + SESSION_LIMIT + 32 * 1024
CHUNK = 1024 * 1024


def entries(bot, journal=False, session=False):
    checked_bot(bot)
    if session and not journal:
        raise ValueError('session frame requires a journal')
    result = (('set.json', 4096), ('backup/receipt.json', 4096),
            ('backup/backup.tar.gz', ARCHIVE_LIMIT), ('inbox/manifest.json', 4096),
            (f'inbox/updates-{bot}.seal', 65), (f'inbox/updates-{bot}.sqlite3', INBOX_LIMIT))
    result += (('journal.json', JOURNAL_LIMIT),) if journal else ()
    return result + (('session.json', SESSION_LIMIT),) if session else result


def features(root):
    names = sorted(os.listdir(root))
    if names == ['backup', 'inbox', 'set.json']:
        return False, False
    if names == ['backup', 'inbox', 'journal.json', 'set.json']:
        return True, False
    if names == ['backup', 'inbox', 'journal.json', 'session.json', 'set.json']:
        return True, True
    raise ValueError('backup set has unexpected entries')


def directory(root, name):
    return private_root(root / name, 0) if name else private_root(root, 0)


def copy_exact(source, output, size, check_space):
    remaining = size
    while remaining:
        data = source.read(min(CHUNK, remaining))
        if not data:
            raise ValueError('incomplete backup data')
        output.write(data)
        remaining -= len(data)
        check_space()


def pack(root, bot, output, check_space=lambda: None):
    root = private_root(Path(root), 0)
    journal, session = features(root)
    if sorted(os.listdir(directory(root, 'backup'))) != ['backup.tar.gz', 'receipt.json']:
        raise ValueError('backup bundle has unexpected entries')
    if sorted(os.listdir(directory(root, 'inbox'))) != sorted(
            ['manifest.json', f'updates-{bot}.seal', f'updates-{bot}.sqlite3']):
        raise ValueError('backup inbox has unexpected entries')
    output.write(MAGIC_SESSION if session else MAGIC_JOURNAL if journal else MAGIC)
    for path, limit in entries(bot, journal, session):
        subdir, name = os.path.split(path)
        fd = os.open(directory(root, subdir), DIR)
        try:
            source, before = _file(fd, name, os.fstat(fd).st_dev, limit)
            with os.fdopen(source, 'rb') as stream:
                output.write(struct.pack('!Q', before.st_size))
                copy_exact(stream, output, before.st_size, check_space)
                if _signature(os.fstat(stream.fileno())) != _signature(before):
                    raise ValueError('backup file changed during framing')
        finally:
            os.close(fd)
    if output.tell() > MAX_FRAME:
        raise ValueError('backup frame exceeds limit')
    output.flush()
    os.fsync(output.fileno())


def unpack(source, root, bot, check_space=lambda: None):
    root = private_root(Path(root), 0)
    magic = source.read(len(MAGIC))
    if os.listdir(root) or magic not in (MAGIC, MAGIC_JOURNAL, MAGIC_SESSION):
        raise ValueError('invalid backup frame')
    for subdir in ('backup', 'inbox'):
        (root / subdir).mkdir(mode=0o700)
    for path, limit in entries(bot, magic != MAGIC, magic == MAGIC_SESSION):
        length = source.read(8)
        if len(length) != 8:
            raise ValueError('incomplete backup frame')
        size = struct.unpack('!Q', length)[0]
        if not 0 < size <= limit:
            raise ValueError('invalid backup frame entry size')
        target = root / path
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, 'wb') as output:
            copy_exact(source, output, size, check_space)
            output.flush()
            os.fsync(output.fileno())
    if source.read(1):
        raise ValueError('backup frame has trailing data')
    for path in (root / 'backup', root / 'inbox', root):
        fd = os.open(path, DIR)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
