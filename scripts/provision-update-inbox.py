#!/usr/bin/env python3
"""Provision a fresh test-bot update inbox without replacing existing state."""
import argparse
import json
import os
from pathlib import Path
import sys

from t4panel_update_store import UpdateStore

INBOX_ROOT = Path('/var/lib/t4panel-updates')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bot_id')
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('inbox provisioning requires root')
    try:
        UpdateStore.provision(args.bot_id, INBOX_ROOT)
    except Exception:
        print('inbox provisioning failed; inspect existing state before recovery', file=sys.stderr)
        return 1
    print(json.dumps({'botId': args.bot_id, 'provisioned': True}, separators=(',', ':')))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
