#!/usr/bin/env python3
"""Verify one prepared static test-pilot database account, without attaching it."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys

from t4panel_database_credential_record import load
from t4panel_pilot_php_config import BOT, inspect

SPEC = importlib.util.spec_from_file_location('prepare_static_pilot',
    Path(__file__).with_name('prepare-static-pilot-database-account.py'))
PREP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PREP)


def check(expected_agent, purpose, *, trees=PREP.TREES, vault=PREP.VAULT, php='/usr/bin/php', tokenizer=None):
    pilot, initial = PREP.inspect_pilot(expected_agent, trees, php, tokenizer)
    socket = PREP.ACCOUNT.database_socket(pilot.binding)
    socket_info = socket.lstat()
    protected = PREP.ACCOUNT.vault_fd(vault)
    try:
        pinned = os.fstat(protected)
        record, initial_record = load(protected, BOT, purpose, pilot.binding)
        PREP.ACCOUNT.sql.verify(socket, record['database'], record['username'], record['password'])
        pilot.verify()
        if inspect(trees, pilot.owner, php, tokenizer) != initial:
            raise ValueError('pilot configuration changed')
        socket_after = socket.lstat()
        if (socket_after.st_dev, socket_after.st_ino) != (socket_info.st_dev, socket_info.st_ino):
            raise ValueError('pilot database socket changed')
        current = Path(vault).lstat()
        if (current.st_dev, current.st_ino, current.st_uid, current.st_mode) != (
                pinned.st_dev, pinned.st_ino, pinned.st_uid, pinned.st_mode):
            raise ValueError('credential vault changed')
        verified, final_record = load(protected, BOT, purpose, pilot.binding)
        if verified != record or final_record != initial_record:
            raise ValueError('credential record changed')
        pilot.verify()
        return {'botId': BOT, 'purpose': purpose, 'verified': True, 'attachmentChecked': False,
                'runtimeChanged': False}
    finally:
        os.close(protected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--purpose', required=True, choices=('runtime', 'panel'))
    parser.add_argument('expected_agent_sha256')
    args = parser.parse_args()
    try:
        print(json.dumps(check(args.expected_agent_sha256, args.purpose), separators=(',', ':')))
        return 0
    except Exception:
        print('prepared pilot credential could not be verified', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
