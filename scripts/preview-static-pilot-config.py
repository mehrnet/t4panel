#!/usr/bin/env python3
"""Preview a test-pilot config credential change without writing it."""
import argparse
import json
import sys

from t4panel_pilot_php_preview import preview


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('expected_agent_sha256')
    args = parser.parse_args()
    try:
        print(json.dumps(preview(args.expected_agent_sha256), separators=(',', ':')))
        return 0
    except Exception:
        print('pilot config preview failed', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
