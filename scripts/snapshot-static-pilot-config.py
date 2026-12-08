#!/usr/bin/env python3
"""Save a protected point-in-time config preimage for the static test pilot."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

from t4panel_pilot_fpm_identity import FpmIdentity
from t4panel_pilot_php_config import BOT, inspect
from t4panel_pilot_php_preview import CHECK
from t4panel_pilot_selected_php import SelectedPHP
import t4panel_pilot_config_snapshot as snapshot
import t4panel_pilot_snapshot_store as store


def capture(expected_agent):
    if not re.fullmatch(r'[0-9a-f]{64}', expected_agent):
        raise ValueError('invalid agent digest')
    selected = SelectedPHP(FpmIdentity())
    php, tokenizer = str(selected.path), selected.tokenizer
    CHECK.check(expected_agent, 'runtime', php=php, tokenizer=tokenizer)
    pilot, initial = CHECK.PREP.inspect_pilot(expected_agent, CHECK.PREP.TREES, php, tokenizer)
    vault = CHECK.PREP.ACCOUNT.vault_fd(CHECK.PREP.VAULT)
    try:
        pinned = os.fstat(vault)

        def confirm():
            selected.verify()
            pilot.verify()
            current = Path(CHECK.PREP.VAULT).lstat()
            if (current.st_dev, current.st_ino, current.st_uid, current.st_mode) != (
                    pinned.st_dev, pinned.st_ino, pinned.st_uid, pinned.st_mode):
                raise ValueError('credential vault changed')
            if inspect(CHECK.PREP.TREES, pilot.owner, php, tokenizer) != initial:
                raise ValueError('pilot config changed')

        confirm()
        value = snapshot.capture(CHECK.PREP.TREES, pilot.owner, initial)
        token = store.create(vault, value, CHECK.PREP.ACCOUNT.write_new, confirm)
        if store.load(vault, token) != value:
            raise ValueError('config snapshot did not verify')
        confirm()
        return {'botId': BOT, 'snapshotId': token, 'pointInTimeOnly': True, 'runtimeChanged': False}
    finally:
        os.close(vault)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('expected_agent_sha256')
    args = parser.parse_args()
    try:
        print(json.dumps(capture(args.expected_agent_sha256), separators=(',', ':')))
        return 0
    except Exception:
        print('pilot config snapshot failed; inspect protected state before retrying', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
