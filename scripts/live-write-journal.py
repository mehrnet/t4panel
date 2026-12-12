#!/usr/bin/env python3
"""Capture or authenticate private, point-in-time journal evidence for a test bot."""
import argparse
import json
import os
import pwd
import sys

from t4panel_backup_transfer_command import read_key
from t4panel_legacy_transfer_credentials import open_credential, signature
import t4panel_live_journal_format as wire
from t4panel_live_journal_snapshot import capture


def load_snapshot(path):
    fd, before = open_credential(path)
    try:
        data = bytearray()
        while len(data) <= wire.MAX_BYTES:
            part = os.read(fd, min(65536, wire.MAX_BYTES + 1 - len(data)))
            if not part:
                break
            data.extend(part)
        if (len(data) != os.fstat(fd).st_size or signature(os.fstat(fd)) != before
                or signature(os.stat(path, follow_symlinks=False)) != before):
            raise ValueError('snapshot changed while reading')
        return bytes(data)
    finally:
        os.close(fd)


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    shared = argparse.ArgumentParser(add_help=False)
    for name in ('bot-id', 'zone', 'snapshot-id', 'key-file'):
        shared.add_argument('--' + name, required=True)
    commands = result.add_subparsers(dest='command', required=True)
    take = commands.add_parser('capture', parents=[shared])
    for name in ('journal', 'agent-user', 'agent-unit', 'agent-sha256', 'fences', 'session-root', 'destination'):
        take.add_argument('--' + name, required=True)
    take.add_argument('--registry')
    check = commands.add_parser('verify', parents=[shared])
    check.add_argument('--snapshot-file', required=True)
    return result


def run(args):
    if args.command == 'capture':
        owner = pwd.getpwnam(args.agent_user).pw_uid
        return capture(args.bot_id, args.zone, args.snapshot_id, args.key_file, args.journal, owner,
            args.destination, unit=args.agent_unit, expected_agent=args.agent_sha256,
            fences=args.fences, session_root=args.session_root, registry=args.registry)
    value = wire.verify(load_snapshot(args.snapshot_file), args.bot_id, args.zone,
                        args.snapshot_id, read_key(args.key_file))
    return {'botId': args.bot_id, 'snapshotId': args.snapshot_id, 'records': len(value['records']),
            'authenticated': True, 'sourceComplete': False, 'safeToActivate': False}


def main():
    args = parser().parse_args()
    if os.geteuid() != 0:
        raise SystemExit('root is required')
    try:
        print(json.dumps(run(args), separators=(',', ':')))
        return 0
    except (ValueError, RuntimeError, OSError, KeyError) as error:
        print('journal observation failed: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
