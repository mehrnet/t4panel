#!/usr/bin/env python3
"""Preview a test-pilot config credential change without writing it."""
import argparse
import json
import sys

from t4panel_pilot_php_preview import preview
from t4panel_pilot_fpm_identity import FpmIdentity
from t4panel_pilot_selected_php import SelectedPHP


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selected-runtime', action='store_true')
    parser.add_argument('expected_agent_sha256')
    args = parser.parse_args()
    try:
        if args.selected_runtime:
            selected = SelectedPHP(FpmIdentity())
            result = preview(args.expected_agent_sha256, php=str(selected.path), tokenizer=selected.tokenizer)
            selected.verify()
            result.update({'syntaxCheckedBy': 'selected-php', 'phpVersion': selected.version})
        else:
            result = preview(args.expected_agent_sha256)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception:
        print('pilot config preview failed', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
