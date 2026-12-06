#!/usr/bin/env python3
"""Root-only inspection and fenced resolution of test-bot update outcomes."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys

from t4panel_lifecycle import Manager, Readiness, checked_bot
from t4panel_update_resolution import resolve
from t4panel_update_receipts import legacy_uncertain
from t4panel_update_status import observe
from t4panel_update_store import UpdateStore

INBOX = Path('/var/lib/t4panel-updates')
STATUS = Path('/run/t4panel-updates')


def _list(store):
    items = store.uncertain()
    legacy = legacy_uncertain(store.db, [item['updateId'] for item in items])
    uncertain = [{'updateId': str(item['updateId']), 'startedAt': item['startedAt'],
                  **({'legacyRedelivery': True} if item['updateId'] in legacy else {})} for item in items]
    rows = store.db.execute('SELECT update_id,completed_at FROM receipts WHERE payload_hash IS NULL '
                            'ORDER BY update_id LIMIT ?', (100 - len(uncertain),)).fetchall()
    unverified = [{'updateId': str(row[0]), 'completedAt': row[1]} for row in rows]
    return {'botId': store.bot, 'uncertain': uncertain, 'unverifiedReceipts': unverified, 'limitedTo': 100}


def _fallback_count(store):
    table = store.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                             "AND name='legacy_inbox_fallback_receipts'").fetchone()
    return store.db.execute('SELECT COUNT(*) FROM legacy_inbox_fallback_receipts').fetchone()[0] if table else 0


def execute(bot, action, manager, *, root=INBOX, status_root=STATUS, update_id=None):
    checked_bot(bot)
    store = UpdateStore(bot, root, owner=manager.root_uid)
    try:
        if action == 'status':
            count = store.db.execute("SELECT COUNT(*) FROM updates JOIN update_attempts USING(update_id) "
                                     "WHERE state='leased' AND lease_until<=?", (int(store.clock()),)).fetchone()[0]
            unverified = store.db.execute('SELECT COUNT(*) FROM receipts WHERE payload_hash IS NULL').fetchone()[0]
            return {'botId': bot, 'inbox': {**store.stats(), 'uncertain': count, 'unverifiedReceipts': unverified,
                                          'legacyFallbacks': _fallback_count(store)},
                    'worker': observe(status_root, bot, owner=manager.root_uid, clock=store.clock)}
        if action == 'list':
            return _list(store)
        if action not in ('retry', 'acknowledge') or type(update_id) is not int:
            raise ValueError('invalid update resolution')
        return resolve(store, manager, update_id, action, timeout=0)
    finally:
        store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('status', 'list', 'retry', 'acknowledge'))
    parser.add_argument('bot_id')
    parser.add_argument('--update-id', type=int)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('update administration requires root')
    try:
        path = Path(__file__).with_name('public-router-readiness.py')
        spec = importlib.util.spec_from_file_location('t4panel_update_readiness', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        config = module.load_inventory().checked_config(module.CONFIG)
        manager = Manager(Readiness(module, config))
        result = execute(args.bot_id, args.action, manager, update_id=args.update_id)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception:
        print('update administration failed; verify state and inspect the protected inbox', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
