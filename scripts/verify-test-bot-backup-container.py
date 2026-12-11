#!/usr/bin/env python3
"""Verify one authenticated test-bot backup in a constrained container."""
import argparse
import json
from pathlib import Path
import sys

import t4panel_isolated_restore as isolated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bot_id')
    parser.add_argument('operation')
    parser.add_argument('--backup', required=True, type=Path)
    parser.add_argument('--key-file', required=True, type=Path)
    parser.add_argument('--scratch-root', required=True, type=Path)
    parser.add_argument('--image-id', required=True)
    args = parser.parse_args()
    try:
        result = isolated.verify(args.bot_id, args.operation, args.backup,
                                 args.key_file, args.scratch_root, args.image_id)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception as error:
        print('isolated backup verification failed: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
