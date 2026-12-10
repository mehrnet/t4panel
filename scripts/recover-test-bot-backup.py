#!/usr/bin/env python3
"""Recover a recorded interrupted cold backup for one approved test bot."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

from t4panel_backup_transaction import recover


def manager():
    path = Path(__file__).with_name('stopped-test-bot-backup.py')
    spec = importlib.util.spec_from_file_location('backup_recovery_manager', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.manager()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bot_id')
    parser.add_argument('operation')
    parser.add_argument('--recovery-root', type=Path, default=Path('/var/lib/t4panel-test-backups/journal'))
    parser.add_argument('--drain-timeout', type=float, default=30)
    args = parser.parse_args()
    try:
        result = recover(manager(), args.bot_id, args.operation, args.recovery_root,
                         timeout=args.drain_timeout)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception as error:
        print('test-bot backup recovery failed; inspect lifecycle and journal: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
