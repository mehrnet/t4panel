#!/usr/bin/env python3
"""Print the platform image ID for a tested, exported verifier image."""
import argparse
from pathlib import Path
import sys

from t4panel_backup_image_identity import identify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--tested-image', required=True)
    parser.add_argument('--revision', required=True)
    args = parser.parse_args()
    try:
        print(identify(args.archive, args.tested_image, args.revision))
        return 0
    except Exception as error:
        print('image identity check failed: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
