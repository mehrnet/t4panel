#!/usr/bin/env python3
"""Prepare one test-bot database credential; do not attach it or change old accounts."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import secrets
import stat
import sys

import t4panel_database_credential_sql as sql
from t4panel_database_registry_writer import (FENCES, REGISTRY, confirm_lock, directory,
                                              open_file, read_registry)
from t4panel_lifecycle import checked_bot
from t4panel_mutation_fence_seal import verify as verify_bot_seal
from t4panel_source_fence import _mutation

VAULT = Path('/var/lib/t4panel-database-credentials')


def write_new(parent, name, content):
    descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                         0o600, dir_fd=parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, 'wb', closefd=False) as target:
            target.write(content)
            target.flush()
            os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.fsync(parent)


def vault_fd(vault):
    descriptor = directory(vault, 0)
    if stat.S_IMODE(os.fstat(descriptor).st_mode) != 0o700:
        os.close(descriptor)
        raise ValueError('database credential vault must be root-only')
    return descriptor


def prepare(bot, purpose, binding, vault):
    try:
        os.stat(f'{bot}.{purpose}.ready', dir_fd=vault, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError('database credential receipt already exists')
    suffix = 'p' if purpose == 'panel' else 'r'
    user = f't4{bot}{suffix}{secrets.token_hex(6)}'
    password = secrets.token_hex(32)
    entry = {'schema': 1, 'botId': bot, 'purpose': purpose, 'socket': binding['socket'],
             'database': binding['database'], 'username': user, 'password': password}
    name = f'{bot}.{purpose}.json'
    content = (json.dumps(entry, separators=(',', ':')) + '\n').encode()
    write_new(vault, name, content)
    return entry, hashlib.sha256(content).hexdigest()


def database_socket(binding):
    socket = Path(binding['socket'])
    info = socket.lstat()
    if os.path.realpath(socket) != str(socket) or not stat.S_ISSOCK(info.st_mode):
        raise ValueError('invalid database socket')
    parent_owner = socket.parent.lstat().st_uid
    if parent_owner != 0 and parent_owner != pwd.getpwnam('mysql').pw_uid:
        raise ValueError('untrusted database socket owner')
    if info.st_uid not in (0, parent_owner):
        raise ValueError('untrusted database socket owner')
    socket_parent = directory(socket.parent, parent_owner)
    os.close(socket_parent)
    if not sql.exists(socket, binding['database']):
        raise ValueError('database binding does not exist')
    return socket


def provision_locked(bot, purpose, binding, vault, confirm):
    socket = database_socket(binding)
    confirm()
    entry, digest = prepare(bot, purpose, binding, vault)
    confirm()
    sql.create(socket, entry['database'], entry['username'], entry['password'])
    sql.verify(socket, entry['database'], entry['username'], entry['password'])
    confirm()
    receipt = {'schema': 1, 'credentialSha256': digest}
    write_new(vault, f'{bot}.{purpose}.ready', (json.dumps(receipt, separators=(',', ':')) + '\n').encode())
    return {'botId': bot, 'purpose': purpose, 'created': True, 'attached': False}


def provision(bot, purpose, *, path=REGISTRY, fences=FENCES, vault=VAULT):
    checked_bot(bot)
    if os.geteuid() != 0 or purpose not in ('panel', 'runtime'):
        raise ValueError('invalid database credential request')
    parent = directory(Path(path).parent, 0)
    try:
        lock, info = open_file(parent, '.databases.lock', 0, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            confirm_lock(parent, info, 0)
            fence = _mutation(bot, fences, 0)
            try:
                fence_dir = directory(fences, 0)
                try:
                    verify_bot_seal(fence_dir, bot, os.fstat(fence), 0)
                finally:
                    os.close(fence_dir)
                registry, _group = read_registry(parent, Path(path).name, 0)
                binding = next((row for row in registry['bindings'] if row['botId'] == bot), None)
                if binding is None:
                    raise ValueError('database binding is missing')
                protected = vault_fd(vault)
                try:
                    def confirm():
                        current = Path(path).parent.lstat()
                        pinned = os.fstat(parent)
                        if (current.st_dev, current.st_ino) != (pinned.st_dev, pinned.st_ino):
                            raise ValueError('database registry directory changed')
                        current_vault = Path(vault).lstat()
                        pinned_vault = os.fstat(protected)
                        if (current_vault.st_dev, current_vault.st_ino) != (pinned_vault.st_dev, pinned_vault.st_ino):
                            raise ValueError('database credential vault changed')
                        confirm_lock(parent, info, 0)
                        current_fences = directory(fences, 0)
                        try:
                            verify_bot_seal(current_fences, bot, os.fstat(fence), 0)
                        finally:
                            os.close(current_fences)
                    return provision_locked(bot, purpose, binding, protected, confirm)
                finally:
                    os.close(protected)
            finally:
                os.close(fence)
        finally:
            os.close(lock)
    finally:
        os.close(parent)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bot_id')
    parser.add_argument('purpose', choices=('panel', 'runtime'))
    args = parser.parse_args()
    try:
        print(json.dumps(provision(args.bot_id, args.purpose), separators=(',', ':')))
        return 0
    except Exception:
        print('database credential preparation failed; inspect the protected record before retrying', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
