#!/usr/bin/env python3
"""Reconstruct a test-pilot config snapshot into private staging only."""
import argparse
import json
import os
from pathlib import Path
import sys

from t4panel_pilot_php_config import BOT
from t4panel_pilot_php_preview import CHECK
import t4panel_pilot_config_restore as restore
import t4panel_pilot_snapshot_store as store

ROOT = Path('/var/lib/t4panel-pilot-config-recovery')


def prepare(token):
    if os.geteuid() != 0:
        raise PermissionError('config reconstruction requires root')
    store.names(token)
    vault = CHECK.PREP.ACCOUNT.vault_fd(CHECK.PREP.VAULT)
    try:
        value = store.load(vault, token)
        CHECK.PREP.ensure_vault(ROOT)
        root = CHECK.PREP.ACCOUNT.vault_fd(ROOT)
        try:
            pinned_vault, pinned_root = os.fstat(vault), os.fstat(root)
            os.mkdir(token, 0o700, dir_fd=root)
            os.fsync(root)
            stage = CHECK.PREP.ACCOUNT.vault_fd(ROOT / token)
            try:
                pinned_stage = os.fstat(stage)
                restore.materialize(ROOT / token, value)
                if store.load(vault, token) != value:
                    raise ValueError('config snapshot changed')
                for path, pinned in ((CHECK.PREP.VAULT, pinned_vault), (ROOT, pinned_root),
                                     (ROOT / token, pinned_stage)):
                    current = Path(path).lstat()
                    if (current.st_dev, current.st_ino, current.st_uid, current.st_mode) != (
                            pinned.st_dev, pinned.st_ino, pinned.st_uid, pinned.st_mode):
                        raise ValueError('config recovery directory changed')
                ready = {'schema': 1, 'snapshotId': token, 'sha256': value['sha256']}
                CHECK.PREP.ACCOUNT.write_new(stage, 'ready.json',
                                             (json.dumps(ready, separators=(',', ':')) + '\n').encode())
                return {'botId': BOT, 'snapshotId': token, 'prepared': True, 'activated': False}
            finally:
                os.close(stage)
        finally:
            os.close(root)
    finally:
        os.close(vault)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot_id')
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.snapshot_id), separators=(',', ':')))
        return 0
    except Exception:
        print('pilot config reconstruction failed; inspect private staging before retrying', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
