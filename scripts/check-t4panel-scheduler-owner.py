#!/usr/bin/env python3
"""Fence cron execution according to the durable scheduler owner."""
import argparse
import os
from pathlib import Path
import sys

from t4panel_scheduler_owner import ROOT, owner_for


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bot_id")
    parser.add_argument("owner", choices=("legacy", "shared"))
    args = parser.parse_args()
    try:
        root = Path(os.environ.get("T4PANEL_LIFECYCLE_STATE_ROOT", ROOT))
        owner = owner_for(args.bot_id, root)
    except Exception as error:
        print(f"t4panel scheduler ownership guard: {error}", file=sys.stderr)
        return 74
    allowed = owner == args.owner or (owner is None and args.owner == "legacy")
    return 0 if allowed else 75


if __name__ == "__main__":
    raise SystemExit(main())
