#!/usr/bin/env python3
"""Encrypt or recover an existing authenticated stopped test-bot backup set."""
import argparse
import json
import sys

import t4panel_sealed_backup as sealed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('seal', 'unseal'))
    parser.add_argument('bot_id')
    parser.add_argument('operation_id')
    parser.add_argument('source')
    parser.add_argument('destination')
    parser.add_argument('authentication_key')
    parser.add_argument('age_key', help='native age public recipient for seal; private identity file for unseal')
    args = parser.parse_args()
    try:
        action = sealed.seal if args.action == 'seal' else sealed.unseal
        result = action(args.source, args.destination, args.bot_id, args.operation_id,
                        args.authentication_key, args.age_key)
    except Exception as error:
        print('sealed backup failed: ' + type(error).__name__, file=sys.stderr)
        return 1
    print(json.dumps(result, separators=(',', ':')))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
