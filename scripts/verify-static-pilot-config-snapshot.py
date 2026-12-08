#!/usr/bin/env python3
"""Verify a protected test-pilot config snapshot without reading it aloud."""
import argparse
import json
import os
from pathlib import Path
import sys

from t4panel_pilot_php_config import BOT
from t4panel_pilot_php_preview import CHECK
import t4panel_pilot_snapshot_store as store


def verify(token):
    if os.geteuid() != 0:
        raise PermissionError('config snapshot verification requires root')
    vault = CHECK.PREP.ACCOUNT.vault_fd(CHECK.PREP.VAULT)
    try:
        pinned = os.fstat(vault)
        original = store.load(vault, token)
        if store.load(vault, token) != original:
            raise ValueError('config snapshot changed')
        current = Path(CHECK.PREP.VAULT).lstat()
        if (current.st_dev, current.st_ino, current.st_uid, current.st_mode) != (
                pinned.st_dev, pinned.st_ino, pinned.st_uid, pinned.st_mode):
            raise ValueError('credential vault changed')
        return {'botId': BOT, 'snapshotId': token, 'verified': True, 'restoreTested': False}
    finally:
        os.close(vault)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot_id')
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.snapshot_id), separators=(',', ':')))
        return 0
    except Exception:
        print('pilot config snapshot could not be verified', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
