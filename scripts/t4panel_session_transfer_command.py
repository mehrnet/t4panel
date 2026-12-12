#!/usr/bin/env python3
"""Apply authenticated closed-set session state without authorizing activation."""
import grp
from pathlib import Path
import pwd

from t4panel_recovery_complete import names
from t4panel_recovery_session import from_closed, from_complete
from t4panel_session_transfer_agent import SessionAgent
from t4panel_session_transfer_state import merge_state
from t4panel_scheduler_control import control_lock
from t4panel_webhook_config import load


def apply(args, key):
    common = (args.bot_id, args.source, args.target, args.epoch, args.operation, key)
    client, _target, _secret, _updates = load(args.bot_id, root=args.webhook_config_dir)
    if args.command == 'apply-session-from-closed':
        snapshot = from_closed(Path(args.capture_dir), common, client._token)
    else:
        root = Path(args.workspace_dir) / names(args.bot_id, args.operation)[1]
        snapshot = from_complete(root, common, client._token)
    if snapshot is None:
        raise ValueError('recovery set does not include session state')
    user, group = pwd.getpwnam(args.agent_user), grp.getgrnam(args.agent_group)
    if user.pw_uid == 0 or group.gr_gid == 0 or user.pw_gid != group.gr_gid:
        raise ValueError('invalid session transfer agent identity')
    with control_lock(args.bot_id, root=args.control_root):
        agent = SessionAgent(args.agent_unit, args.agent_sha256, user.pw_uid,
                             args.session_root, args.gate_root, args.target)
        result = merge_state(args.session_root, args.session_seals, args.gate_root, user.pw_uid, group.gr_gid,
                             *common, snapshot)
        agent.verify()
    return {**result, 'sessionStateApplied': True, 'safeToActivate': False}
