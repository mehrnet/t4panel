#!/usr/bin/env python3
"""Validate the bot's database binding and write private local credentials."""
import re

from t4panel_database_registry_validate import binding as validate_binding
from t4panel_update_snapshot import _write


def checked_binding(bot, read_binding):
    value = validate_binding(read_binding())
    if value['botId'] != bot or not re.fullmatch(r'/[A-Za-z0-9_./-]{1,200}', value['socket'], re.ASCII):
        raise ValueError('backup database binding does not match the bot')
    return dict(value)


def credentials(path, socket):
    content = ('[client]\nuser=root\nprotocol=socket\nsocket=' + socket + '\n').encode('ascii')
    _write(path, content)
