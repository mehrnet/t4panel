#!/usr/bin/env python3
"""Read private per-bot local webhook configuration from a trusted directory."""
import json
import os
from pathlib import Path
import re
import stat

from t4panel_local_webhook import LocalWebhook, SECRET, validate_target

BOT = re.compile(r'[1-9][0-9]{0,19}\Z', re.ASCII)
ROOT = Path('/etc/t4panel-webhooks')
MAX_BYTES = 16384


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError('duplicate webhook configuration field')
        fields[key] = value
    return fields


def load(bot, *, root=ROOT, owner=0):
    if not isinstance(bot, str) or not BOT.fullmatch(bot):
        raise ValueError('invalid bot ID')
    root = Path(root)
    info = root.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o077
            or os.path.realpath(root) != str(root)):
        raise ValueError('unsafe webhook configuration directory')
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        actual = os.fstat(directory)
        if (actual.st_dev, actual.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError('webhook configuration directory changed')
        descriptor = os.open(bot + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                             dir_fd=directory)
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_BYTES):
                raise ValueError('unsafe webhook configuration file')
            with os.fdopen(descriptor, 'rb', closefd=False) as source:
                content = source.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES:
                raise ValueError('webhook configuration too large')
        finally:
            os.close(descriptor)
    finally:
        os.close(directory)
    try:
        document = json.loads(content, object_pairs_hook=unique_fields)
        return validate(bot, document)
    except (ValueError, TypeError, UnicodeError):
        raise ValueError('invalid webhook configuration') from None


def validate(bot, document):
    required = {'schema', 'botId', 'token', 'target', 'apiHost', 'apiPort'}
    optional = {'secretToken', 'allowedUpdates'}
    if (not isinstance(document, dict) or not required <= document.keys()
            or set(document) - required - optional or type(document['schema']) is not int
            or document['schema'] != 1 or document['botId'] != bot):
        raise ValueError('invalid webhook configuration')
    client = LocalWebhook(bot, document['token'], host=document['apiHost'], port=document['apiPort'])
    target = validate_target(document['target'])
    secret = document.get('secretToken')
    if secret is not None and (not isinstance(secret, str) or not SECRET.fullmatch(secret)):
        raise ValueError('invalid webhook configuration')
    updates = document.get('allowedUpdates')
    if updates is not None and (not isinstance(updates, list) or len(updates) > 128
            or any(not isinstance(item, str) or not re.fullmatch(r'[a-z_]{1,64}', item) for item in updates)
            or len(set(updates)) != len(updates)):
        raise ValueError('invalid webhook configuration')
    return client, target, secret, updates
