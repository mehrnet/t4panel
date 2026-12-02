#!/usr/bin/env python3
"""Read private bot-scoped update delivery configuration."""
import json
import os
from pathlib import Path
import stat

from t4panel_lifecycle import checked_bot
from t4panel_update_fastcgi import validate_context, validate_script
from t4panel_webhook_config import load as load_webhook, unique_fields

MAX_BYTES = 16384


def _read(bot, root, owner):
    root = Path(root)
    info = root.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o077
            or os.path.realpath(root) != str(root)):
        raise ValueError('unsafe update configuration directory')
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        actual = os.fstat(directory)
        if (actual.st_dev, actual.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError('update configuration directory changed')
        descriptor = os.open(bot + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                             dir_fd=directory)
        try:
            metadata = os.fstat(descriptor)
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != owner or metadata.st_nlink != 1
                    or stat.S_IMODE(metadata.st_mode) != 0o600 or metadata.st_size > MAX_BYTES):
                raise ValueError('unsafe update configuration file')
            with os.fdopen(descriptor, 'rb', closefd=False) as source:
                content = source.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES:
                raise ValueError('update configuration too large')
            return json.loads(content, object_pairs_hook=unique_fields)
        finally:
            os.close(descriptor)
    finally:
        os.close(directory)


def load(bot, *, root, webhook_root, port, owner=0):
    """Return a private delivery context only for the matching local receiver."""
    checked_bot(bot)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('invalid update receiver port')
    try:
        document = _read(bot, root, owner)
        required = {'schema', 'botId', 'script', 'host'}
        optional = {'remoteAddress', 'queryParams'}
        if (not isinstance(document, dict) or not required <= document.keys()
                or set(document) - required - optional or type(document['schema']) is not int
                or document['schema'] != 1 or document['botId'] != bot):
            raise ValueError('invalid update configuration')
        validate_script(document['script'])
        _client, target, secret, _updates = load_webhook(bot, root=webhook_root, owner=owner)
        if target != f'http://127.0.0.1:{port}/{bot}' or secret is None:
            raise ValueError('webhook does not target the authenticated local receiver')
        remote, _query = validate_context(document['host'], secret,
                                          document.get('remoteAddress', '127.0.0.1'),
                                          document.get('queryParams'))
        return {'botId': bot, 'script': document['script'], 'host': document['host'],
                'secretToken': secret, 'remoteAddress': remote,
                'queryParams': document.get('queryParams')}
    except (ValueError, TypeError, UnicodeError):
        raise ValueError('invalid update delivery configuration') from None
