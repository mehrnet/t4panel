#!/usr/bin/env python3
"""Cold-capture one approved test bot, then resume it under the lifecycle lock."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import pwd
import secrets
import sys

from t4panel_backup_agent_guard import AgentGuard
from t4panel_database_registry_writer import REGISTRY, directory, read_registry
from t4panel_lifecycle import Manager, Readiness, checked_bot
from t4panel_stopped_backup import capture_running

FENCES = Path('/var/lib/t4panel-mutation-fences')
INBOX = Path('/var/lib/t4panel-updates')
WORKTREES = Path('/t4panel')
AGENT_USER = 't4panel-agent'
RECOVERY = Path('/var/lib/t4panel-test-backups/journal')


def binding(bot):
    parent = directory(REGISTRY.parent, 0)
    try:
        document, _group = read_registry(parent, REGISTRY.name, 0)
    finally:
        os.close(parent)
    row = next((entry for entry in document['bindings'] if entry['botId'] == bot), None)
    if row is None:
        raise ValueError('test bot has no database registry binding')
    return row


def manager():
    path = Path(__file__).with_name('public-router-readiness.py')
    spec = importlib.util.spec_from_file_location('backup_readiness', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return Manager(Readiness(module, module.load_inventory().checked_config(module.CONFIG)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bot_id')
    parser.add_argument('--agent-sha256', required=True)
    parser.add_argument('--key-file', required=True, type=Path)
    parser.add_argument('--destination-root', required=True, type=Path)
    parser.add_argument('--recovery-root', type=Path, default=RECOVERY)
    parser.add_argument('--drain-timeout', type=float, default=30)
    args = parser.parse_args()
    try:
        checked_bot(args.bot_id)
        if os.geteuid() != 0:
            raise PermissionError('backup requires root')
        operation = secrets.token_hex(16)
        agent = AgentGuard('t4panel-agent.service', args.agent_sha256, FENCES,
                           pwd.getpwnam(AGENT_USER).pw_uid, registry=REGISTRY, worktrees=WORKTREES)
        result = capture_running(manager(), args.bot_id, WORKTREES, lambda: binding(args.bot_id),
                                 args.key_file, args.destination_root / (args.bot_id + '-' + operation),
                                 operation, guard=agent, fences=FENCES, inbox_root=INBOX,
                                 recovery_root=args.recovery_root,
                                 timeout=args.drain_timeout)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception as error:
        print('test-bot backup failed; inspect lifecycle and destination before retrying: '
              + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
