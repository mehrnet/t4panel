#!/usr/bin/env python3
"""Interrupt a synthetic redelivery before or after its inbox commit."""
import os
from pathlib import Path
import sys

import t4panel_update_receipts as receipts
from t4panel_update_store import UpdateStore

bot, root, point = sys.argv[1:]
store = UpdateStore(bot, Path(root), owner=os.geteuid())
payload = {'update_id': 3, 'message': {'text': 'synthetic'}}
if point == 'before':
    original = receipts.quarantine_redelivery
    def interrupt(*args):
        original(*args)
        os._exit(79)
    receipts.quarantine_redelivery = interrupt
elif point != 'after':
    raise ValueError('invalid interruption point')
store.enqueue(payload, quarantine_legacy=True)
os._exit(80)
