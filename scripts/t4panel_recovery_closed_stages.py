#!/usr/bin/env python3
"""Remove only bounded incomplete receive stages for one recovery operation."""
import os
import re

from t4panel_backup_paths import mount_id
from t4panel_recovery_inbox_stages import files as inbox_files, remove_directory
from t4panel_telegram_install_paths import DIR
from t4panel_telegram_state_snapshot import MAX_ARCHIVE

TOKEN = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)


def layout(bot, operation):
    return {'closed.json': 4096, 'session.json': 4096, 'source': inbox_files(bot),
            'telegram': {f'telegram-state-{bot}-{operation}.tar.gz': MAX_ARCHIVE}}


def clean(root, bot, operation):
    prefix = f'.incoming-closed-{bot}-{operation}-'
    parent = os.open(root, DIR)
    try:
        mount = mount_id(parent)
        names = [name for name in os.listdir(parent) if name.startswith(prefix)]
        if len(names) > 512 or any(not TOKEN.fullmatch(name[len(prefix):]) for name in names):
            raise ValueError('invalid closed recovery staging name')
        for name in names:
            remove_directory(parent, name, {'tree': layout(bot, operation)}, mount)
        os.fsync(parent)
    finally:
        os.close(parent)
