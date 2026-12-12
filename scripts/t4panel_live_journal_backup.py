#!/usr/bin/env python3
"""Authenticate a bot's journal observation in a stopped test-bot backup."""
import hashlib
import hmac
import os
from pathlib import Path

from t4panel_recovery_capture import read_input
from t4panel_telegram_install_paths import DIR, private_root
import t4panel_live_journal_format as wire
import t4panel_sealed_backup_auth as auth
import t4panel_stopped_backup_set as stopped


def snapshot(parent, root, bot, source, operation, key):
    info = private_root(root, 0).stat()
    opened = os.fstat(parent)
    if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
        raise ValueError('backup directory changed')
    header = auth.header(root, bot, operation, key)
    expected = ['backup', 'inbox', 'journal.json', 'set.json']
    if header['schema'] in stopped.SESSION_SCHEMAS:
        expected.insert(3, 'session.json')
    if (header['schema'] not in stopped.JOURNAL_SCHEMAS or header['journalZone'] != source
            or sorted(os.listdir(parent)) != expected):
        raise ValueError('journal backup identity does not match')
    raw = read_input(parent, 'journal.json', wire.MAX_BYTES)
    digest = header['journalSha256']
    if not isinstance(digest, str) or not stopped.TAG.fullmatch(digest) \
            or not hmac.compare_digest(digest, hashlib.sha256(raw).hexdigest()):
        raise ValueError('journal backup digest changed')
    value = wire.verify(raw, bot, source, operation, stopped.journal_key(key))
    named = root.lstat()
    if (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino):
        raise ValueError('backup directory changed')
    return raw, value


def open_backup(path):
    root = private_root(Path(path), 0)
    return root, os.open(root, DIR)
