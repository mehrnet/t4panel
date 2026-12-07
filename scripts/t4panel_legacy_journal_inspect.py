#!/usr/bin/env python3
"""Inspect authenticated legacy journal evidence for a stopped test bot."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys

from t4panel_legacy_journal_compare import compare
from t4panel_lifecycle import Manager, Readiness, checked_bot
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_update_store import UpdateStore

INBOX = Path('/var/lib/t4panel-updates')


def read_capture_key(path):
    """Read the exact private capture key without following a symlink."""
    path = Path(path)
    if not path.is_absolute() or path.name in ('', '.', '..'):
        raise ValueError('invalid capture key path')
    parent = private_root(path.parent, 0)
    directory = os.open(parent, DIR)
    try:
        parent_info = os.fstat(directory)
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_dev != parent_info.st_dev
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or not 32 <= info.st_size <= 64):
                raise ValueError('unsafe capture key')
            key = os.read(fd, 65)
            after = os.fstat(fd)
            before = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            current = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            if len(key) != info.st_size or before != current:
                raise ValueError('capture key changed while reading')
            return key
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def inspect(bot, operation, epoch, generation, key_path, evidence, inbox, manager, *, root=INBOX, offset=0, limit=100):
    """Return a bounded page, without modifying an inbox or releasing its fence."""
    if os.geteuid() != 0 or manager.root_uid != 0:
        raise PermissionError('journal inspection requires root')
    checked_bot(bot)
    key = read_capture_key(key_path)
    store = UpdateStore(bot, root, owner=0)
    try:
        return compare(store, manager, operation, epoch, generation, key, evidence, inbox, offset=offset, limit=limit)
    finally:
        store.close()


def _manager():
    path = Path(__file__).with_name('public-router-readiness.py')
    spec = importlib.util.spec_from_file_location('t4panel_journal_readiness', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = module.load_inventory().checked_config(module.CONFIG)
    return Manager(Readiness(module, config))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bot-id', required=True)
    parser.add_argument('--operation', required=True)
    parser.add_argument('--epoch', required=True, type=int)
    parser.add_argument('--source-generation', required=True)
    parser.add_argument('--key-file', required=True)
    parser.add_argument('--evidence-dir', required=True)
    parser.add_argument('--inbox-capture-dir', required=True)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--limit', type=int, default=100)
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error('journal inspection requires root')
    try:
        result = inspect(args.bot_id, args.operation, args.epoch, args.source_generation, args.key_file,
                         args.evidence_dir, args.inbox_capture_dir, _manager(), offset=args.offset, limit=args.limit)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception:
        print('journal inspection failed; keep the bot fenced and inspect the protected inputs', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
