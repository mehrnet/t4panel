#!/usr/bin/env python3
"""Attest a compatible shared agent before it starts against a live journal."""
import argparse
import json
import os
import pwd
import sys

from t4panel_journal_start_guard import attest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('agent', 'agent-user', 'policy', 'journal-root', 'attestation-root'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    try:
        owner = pwd.getpwnam(args.agent_user).pw_uid
        result = attest(os.environ.get('INVOCATION_ID'), args.agent, args.policy,
                        args.journal_root, owner, args.attestation_root)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except (ValueError, RuntimeError, OSError, KeyError) as error:
        print('journal startup guard failed: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
