#!/usr/bin/env python3
"""Reconstruct a test-pilot config snapshot into private staging only."""
import argparse
import json
import os
from pathlib import Path
import sys

from t4panel_database_credential_record import stamp
from t4panel_pilot_php_config import BOT
from t4panel_pilot_php_preview import CHECK
from t4panel_webhook_config import unique_fields
import t4panel_pilot_config_restore as restore
import t4panel_pilot_snapshot_store as store

ROOT = Path('/var/lib/t4panel-pilot-config-recovery')


def stable(path, pinned):
    current = Path(path).lstat()
    if (current.st_dev, current.st_ino, current.st_uid, current.st_mode) != (
            pinned.st_dev, pinned.st_ino, pinned.st_uid, pinned.st_mode):
        raise ValueError('config recovery directory changed')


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
                    stable(path, pinned)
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


def verify(token):
    if os.geteuid() != 0:
        raise PermissionError('config reconstruction verification requires root')
    store.names(token)
    vault = CHECK.PREP.ACCOUNT.vault_fd(CHECK.PREP.VAULT)
    try:
        root = CHECK.PREP.ACCOUNT.vault_fd(ROOT)
        try:
            stage = CHECK.PREP.ACCOUNT.vault_fd(ROOT / token)
            try:
                pinned = [(CHECK.PREP.VAULT, os.fstat(vault)), (ROOT, os.fstat(root)),
                          (ROOT / token, os.fstat(stage))]
                value = store.load(vault, token)
                receipt_raw = store.read(stage, 'ready.json', 4096)
                receipt = json.loads(receipt_raw, object_pairs_hook=unique_fields)
                if (not isinstance(receipt, dict) or type(receipt.get('schema')) is not int
                        or receipt != {'schema': 1, 'snapshotId': token, 'sha256': value['sha256']}):
                    raise ValueError('config recovery receipt mismatch')
                fd = os.open('config.php', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=stage)
                try:
                    before = os.fstat(fd)
                    restore.verify(fd, value)
                    if (stamp(before) != stamp(os.fstat(fd))
                            or stamp(before) != stamp(os.stat('config.php', dir_fd=stage, follow_symlinks=False))):
                        raise ValueError('staged config changed')
                finally:
                    os.close(fd)
                if store.load(vault, token) != value or store.read(stage, 'ready.json', 4096) != receipt_raw:
                    raise ValueError('config recovery changed')
                for path, info in pinned:
                    stable(path, info)
                return {'botId': BOT, 'snapshotId': token, 'verified': True, 'activated': False}
            finally:
                os.close(stage)
        finally:
            os.close(root)
    finally:
        os.close(vault)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('snapshot_id')
    args = parser.parse_args()
    try:
        result = verify(args.snapshot_id) if args.verify else prepare(args.snapshot_id)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception:
        print('pilot config reconstruction failed; inspect private staging before retrying', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
