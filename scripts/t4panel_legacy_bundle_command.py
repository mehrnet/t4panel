#!/usr/bin/env python3
"""Import and review one received legacy bundle; never activate the bot."""
import argparse
import json
import os
import sys

from t4panel_legacy_bundle_import import import_bundle
from t4panel_legacy_journal_inspect import INBOX, _manager, read_capture_key
from t4panel_lifecycle import checked_bot
from t4panel_update_store import UpdateStore


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('bot-id', 'operation', 'source-generation', 'source', 'target', 'key-file', 'bundle-dir'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--epoch', type=int, required=True)
    parser.add_argument('--inbox-root', default=str(INBOX))
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--limit', type=int, default=100)
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error('legacy bundle import requires root')
    store = None
    try:
        checked_bot(args.bot_id)
        key = read_capture_key(args.key_file)
        manager = _manager()
        store = UpdateStore(args.bot_id, args.inbox_root, owner=0)
        result = import_bundle(store, manager, args.operation, args.epoch, args.source_generation, key,
                               args.bundle_dir, source=args.source, target=args.target, offset=args.offset, limit=args.limit)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception:
        print(json.dumps({'ok': False, 'importMayHaveCommitted': True, 'safeToActivate': False,
                          'message': 'Keep the target fenced; inspect and retry the same bundle.'}), file=sys.stderr)
        return 1
    finally:
        if store is not None:
            store.close()


if __name__ == '__main__':
    raise SystemExit(main())
