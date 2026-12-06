#!/usr/bin/env python3
"""Terminate a disposable import process before or immediately after commit."""
import os
import sys
from unittest.mock import patch

import t4panel_legacy_inbox_apply as importer
from t4panel_legacy_inbox_auth import verify_snapshot
from t4panel_update_store import UpdateStore

OPERATION, KEY, EPOCH = 'a' * 32, b'k' * 32, 2


def run(bot, inbox, snapshot, tag, mode):
    store = UpdateStore(bot, inbox, owner=0, clock=lambda: 100)
    observed = verify_snapshot(bot, OPERATION, EPOCH, KEY, tag, snapshot, 0)
    original = importer.read_pending
    def interrupt(root, update_id, owner):
        if mode == 'before' and update_id == 2:
            os._exit(73)
        return original(root, update_id, owner)
    with patch.object(importer, 'read_pending', side_effect=interrupt):
        importer.apply(store, OPERATION, EPOCH, tag, snapshot, observed, 0)
    if mode == 'after':
        os._exit(74)
    raise RuntimeError('invalid crash fixture mode')


if __name__ == '__main__':
    if len(sys.argv) != 6 or sys.argv[5] not in ('before', 'after'):
        raise RuntimeError('invalid crash fixture arguments')
    run(*sys.argv[1:])
