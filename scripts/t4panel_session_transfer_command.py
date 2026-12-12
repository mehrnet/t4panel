#!/usr/bin/env python3
"""Apply authenticated closed-set session state without authorizing activation."""
import grp
import hashlib
import hmac
from pathlib import Path
import pwd

from t4panel_recovery_closed_verify import validate, verify
from t4panel_recovery_workspace_verify import read_private
from t4panel_session_transfer_agent import SessionAgent
from t4panel_session_transfer_state import merge_state
from t4panel_webhook_config import load


def apply_closed(args, key):
    common = (args.bot_id, args.source, args.target, args.epoch, args.operation, key)
    client, _target, _secret, _updates = load(args.bot_id, root=args.webhook_config_dir)
    root = Path(args.capture_dir)
    report = verify(root, *common, client._token)
    if not report['sessionStateIncluded']:
        raise ValueError('closed recovery set does not include session state')
    header = validate(read_private(root, 'closed.json', 4096), *common)
    snapshot = read_private(root, 'session.json', 4096)
    if header['schema'] != 2 or not hmac.compare_digest(header['sessionSha256'], hashlib.sha256(snapshot).hexdigest()):
        raise ValueError('closed recovery session state changed')
    user, group = pwd.getpwnam(args.agent_user), grp.getgrnam(args.agent_group)
    if user.pw_uid == 0 or group.gr_gid == 0 or user.pw_gid != group.gr_gid:
        raise ValueError('invalid session transfer agent identity')
    agent = SessionAgent(args.agent_unit, args.agent_sha256, user.pw_uid, args.session_root, args.gate_root, args.target)
    result = merge_state(args.session_root, args.session_seals, args.gate_root, user.pw_uid, group.gr_gid,
                         *common, snapshot)
    agent.verify()
    return {**result, 'sessionStateApplied': True, 'safeToActivate': False}
