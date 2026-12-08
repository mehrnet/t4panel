#!/usr/bin/env python3
"""Prepare, but never attach, a scoped account for the static test pilot."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys

from t4panel_database_registry_writer import directory
from t4panel_pilot_php_config import BOT, inspect
from t4panel_pilot_static_identity import StaticPilot

SPEC = importlib.util.spec_from_file_location('credential_preparation',
    Path(__file__).with_name('provision-test-database-account.py'))
ACCOUNT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ACCOUNT)
VAULT = Path('/var/lib/t4panel-database-credentials')
TREES = Path('/t4panel')


def ensure_vault(path):
    path = Path(path)
    parent = directory(path.parent, 0)
    try:
        try:
            os.mkdir(path.name, 0o700, dir_fd=parent)
            os.fsync(parent)
        except FileExistsError:
            pass
    finally:
        os.close(parent)


def inspect_pilot(expected_agent, trees, php, tokenizer=None):
    pilot = StaticPilot(expected_agent)
    initial = inspect(trees, pilot.owner, php, tokenizer)
    fields = initial['fields']
    if (fields['$dbhost']['value'] != 'localhost'
            or fields['$dbname']['value'] != pilot.binding['database']):
        raise ValueError('pilot PHP database does not match the static binding')
    return pilot, initial


def check(expected_agent, *, trees=TREES, php='/usr/bin/php'):
    pilot, initial = inspect_pilot(expected_agent, trees, php)
    ACCOUNT.database_socket(pilot.binding)
    pilot.verify()
    if inspect(trees, pilot.owner, php) != initial:
        raise ValueError('pilot configuration changed')
    return {'botId': BOT, 'staticPilot': True, 'databaseMatched': True, 'runtimeChanged': False}


def prepare(expected_agent, *, purpose='runtime', trees=TREES, vault=VAULT, php='/usr/bin/php'):
    if purpose not in ('runtime', 'panel'):
        raise ValueError('invalid pilot credential purpose')
    pilot, initial = inspect_pilot(expected_agent, trees, php)
    ensure_vault(vault)
    protected = ACCOUNT.vault_fd(vault)
    try:
        def confirm():
            current, pinned = Path(vault).lstat(), os.fstat(protected)
            if ((current.st_dev, current.st_ino) != (pinned.st_dev, pinned.st_ino)
                    or current.st_uid != 0 or stat.S_IMODE(current.st_mode) != 0o700
                    or not stat.S_ISDIR(current.st_mode)):
                raise ValueError('database credential vault changed')
            pilot.verify()
            if inspect(trees, pilot.owner, php) != initial:
                raise ValueError('pilot configuration changed')
        result = ACCOUNT.provision_locked(BOT, purpose, pilot.binding, protected, confirm)
        result.update({'staticPilot': True, 'runtimeChanged': False})
        return result
    finally:
        os.close(protected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='inspect the pilot without creating an account')
    parser.add_argument('--purpose', choices=('runtime', 'panel'), default='runtime')
    parser.add_argument('expected_agent_sha256')
    args = parser.parse_args()
    try:
        result = (check(args.expected_agent_sha256) if args.check
                  else prepare(args.expected_agent_sha256, purpose=args.purpose))
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception:
        print('pilot credential preparation failed; inspect protected state before retrying', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
