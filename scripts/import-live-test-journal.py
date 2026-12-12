#!/usr/bin/env python3
"""Import one test-bot backup journal behind an existing target access gate."""
import argparse
import json
import os
from pathlib import Path
import pwd
import sys

from t4panel_backup_auth import read_key
from t4panel_live_journal_import import import_backup
from t4panel_telegram_install_paths import private_root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('bot-id', 'source-zone', 'target-zone', 'backup-operation', 'operation', 'key-file', 'backup',
                 'agent-unit', 'agent-sha256', 'agent-user', 'journal-root', 'fences', 'gate-root',
                 'session-root', 'control-root', 'policy-path', 'attestation-root'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    try:
        if os.geteuid() != 0:
            raise PermissionError('root is required')
        private_root(Path(args.key_file).parent, 0)
        key = read_key(args.key_file)
        owner = pwd.getpwnam(args.agent_user).pw_uid
        result = import_backup(args.bot_id, args.source_zone, args.target_zone, args.backup_operation,
            args.operation, key, args.backup, unit=args.agent_unit, expected_agent=args.agent_sha256,
            owner=owner, journal_root=args.journal_root, fences=args.fences, gate_root=args.gate_root,
            session_root=args.session_root, control_root=args.control_root, policy_path=args.policy_path,
            attestation_root=args.attestation_root)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except (ValueError, RuntimeError, OSError, KeyError) as error:
        print('live journal import failed: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
