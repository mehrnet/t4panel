#!/usr/bin/env python3
"""Pin one bot's panel credential to a protected dynamic agent registry."""
import hmac
import os
from pathlib import Path

from t4panel_database_registry_writer import directory, read_registry
from t4panel_lifecycle import checked_bot


class BoundPanel:
    def __init__(self, bot, registry, socket, database, accounts):
        checked_bot(bot)
        self.bot, self.path = bot, Path(registry)
        if not self.path.is_absolute() or self.path.name in ('', '.', '..'):
            raise ValueError('invalid database registry path')
        self.socket, self.database = str(socket), database
        if not isinstance(accounts, list) or any(not isinstance(row, dict) for row in accounts):
            raise ValueError('invalid panel account identity')
        if any(not isinstance(row.get('username'), str) for row in accounts):
            raise ValueError('invalid database account identity')
        self.users = frozenset(row['username'] for row in accounts)
        panels = [row for row in accounts if row.get('purpose') == 'panel']
        if len(panels) != 1 or not isinstance(panels[0].get('username'), str) \
                or not isinstance(panels[0].get('password'), str):
            raise ValueError('invalid panel account identity')
        self.user, self.password = panels[0]['username'], panels[0]['password']
        descriptor = directory(self.path.parent, 0)
        try:
            info = os.fstat(descriptor)
            self.parent = (info.st_dev, info.st_ino)
        finally:
            os.close(descriptor)
        self.verify()

    def verify(self):
        descriptor = directory(self.path.parent, 0)
        try:
            info = os.fstat(descriptor)
            if (info.st_dev, info.st_ino) != self.parent:
                raise ValueError('database registry directory changed')
            registry, _group = read_registry(descriptor, self.path.name, 0)
            selected = [row for row in registry['bindings'] if row['botId'] == self.bot]
            if len(selected) != 1:
                raise ValueError('bot database binding is missing')
            row = selected[0]
            if (row['database'] != self.database or row['socket'] != self.socket or row['username'] != self.user
                    or not hmac.compare_digest(row['password'].encode(), self.password.encode())):
                raise ValueError('panel database binding changed')
            if any(other['botId'] != self.bot and other['username'] in self.users for other in registry['bindings']):
                raise ValueError('database account is shared')
        finally:
            os.close(descriptor)
