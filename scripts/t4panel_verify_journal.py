#!/usr/bin/env python3
"""Remember an in-flight contained backup verifier across launcher crashes."""
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from t4panel_backup_restore import publish_new, sync_directory
from t4panel_telegram_install_paths import private_root
from t4panel_webhook_config import unique_fields

NAME = '.contained-verify-inflight.json'
LABEL = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)


def read(root):
    root = private_root(Path(root), 0)
    try:
        fd = os.open(root / NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or before.st_nlink != 1
                or stat.S_IMODE(before.st_mode) != 0o600 or not 1 <= before.st_size <= 256):
            raise ValueError('unsafe contained verifier journal')
        content = os.read(fd, 257)
        after = os.fstat(fd)
        if (len(content) != before.st_size or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)):
            raise ValueError('contained verifier journal changed')
    finally:
        os.close(fd)
    value = json.loads(content, object_pairs_hook=unique_fields)
    if (not isinstance(value, dict) or set(value) != {'schema', 'label'}
            or type(value['schema']) is not int or value['schema'] != 1
            or not isinstance(value['label'], str) or not LABEL.fullmatch(value['label'])):
        raise ValueError('invalid contained verifier journal')
    return value['label']


def create(root, label):
    root = private_root(Path(root), 0)
    if not isinstance(label, str) or not LABEL.fullmatch(label):
        raise ValueError('invalid contained verifier identity')
    fd, temporary = tempfile.mkstemp(prefix='.contained-verify-', dir=root)
    try:
        with os.fdopen(fd, 'wb') as output:
            os.fchmod(output.fileno(), 0o600)
            output.write((json.dumps({'schema': 1, 'label': label}, separators=(',', ':')) + '\n').encode())
            output.flush()
            os.fsync(output.fileno())
        publish_new(temporary, root / NAME)
        sync_directory(root)
    finally:
        Path(temporary).unlink(missing_ok=True)


def clear(root, label):
    root = private_root(Path(root), 0)
    if read(root) != label:
        raise ValueError('contained verifier journal identity changed')
    (root / NAME).unlink()
    sync_directory(root)
