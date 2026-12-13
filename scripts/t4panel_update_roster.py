#!/usr/bin/env python3
"""Read a protected, bounded roster for the shared test-bot update receiver."""
import json
import os
from pathlib import Path
import stat

from t4panel_lifecycle import checked_bot
from t4panel_webhook_config import unique_fields

from t4panel_scheduler_roster import MAX_BOTS, MAX_BYTES


def read(path, *, owner=0):
    path = Path(path)
    parent = path.parent
    info = parent.lstat()
    if (not path.is_absolute() or os.path.realpath(parent) != str(parent)
            or not stat.S_ISDIR(info.st_mode) or info.st_uid != owner
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError('unsafe update roster directory')
    directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        pinned = os.fstat(directory)
        if (pinned.st_dev, pinned.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError('update roster directory changed')
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                             dir_fd=directory)
        try:
            metadata = os.fstat(descriptor)
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != owner or metadata.st_nlink != 1
                    or stat.S_IMODE(metadata.st_mode) != 0o600 or metadata.st_size > MAX_BYTES):
                raise ValueError('unsafe update roster file')
            with os.fdopen(descriptor, 'rb', closefd=False) as source:
                content = source.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES:
                raise ValueError('update roster is too large')
        finally:
            os.close(descriptor)
    finally:
        os.close(directory)
    document = json.loads(content, object_pairs_hook=unique_fields)
    if (not isinstance(document, dict) or set(document) != {'schema', 'botIds'}
            or type(document['schema']) is not int or document['schema'] != 1
            or not isinstance(document['botIds'], list) or not 1 <= len(document['botIds']) <= MAX_BOTS):
        raise ValueError('invalid update roster')
    bots = document['botIds']
    for bot in bots:
        if not isinstance(bot, str):
            raise ValueError('invalid bot in update roster')
        checked_bot(bot)
    if len(set(bots)) != len(bots):
        raise ValueError('duplicate bot in update roster')
    return tuple(bots)
