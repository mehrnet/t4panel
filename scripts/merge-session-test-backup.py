#!/usr/bin/env python3
"""Merge authenticated test-bot backup session state behind an existing access gate."""
import argparse
import grp
import json
import os
from pathlib import Path
import pwd
import sys

from t4panel_backup_auth import read_key
from t4panel_session_backup_merge import merge
from t4panel_telegram_install_paths import private_root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('bot-id', 'source-zone', 'target-zone', 'operation', 'key-file', 'backup',
                 'agent-unit', 'agent-sha256', 'agent-user', 'agent-group', 'session-root',
                 'session-seals', 'gate-root', 'control-root'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    try:
        if os.geteuid() != 0:
            raise PermissionError('root is required')
        private_root(Path(args.key_file).parent, 0)
        key = read_key(args.key_file)
        user, group = pwd.getpwnam(args.agent_user), grp.getgrnam(args.agent_group)
        if user.pw_uid == 0 or group.gr_gid == 0 or user.pw_gid != group.gr_gid:
            raise ValueError('invalid session agent identity')
        result = merge(args.bot_id, args.source_zone, args.target_zone, args.operation, key, args.backup,
            unit=args.agent_unit, expected_agent=args.agent_sha256, owner=user.pw_uid, group=group.gr_gid,
            session_root=args.session_root, session_seals=args.session_seals, gate_root=args.gate_root,
            control_root=args.control_root)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except (ValueError, RuntimeError, OSError, KeyError) as error:
        print('session backup merge failed: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
