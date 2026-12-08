#!/usr/bin/env python3
"""Transfer an offline test-bot SQL journal without activating either zone."""
import argparse
import json
import os
from pathlib import Path
import pwd
import sys

from t4panel_legacy_transfer_credentials import open_credential, signature
from t4panel_telegram_install_paths import DIR, private_root
from t4panel_write_transfer import export_journal, import_journal
from t4panel_write_transfer_format import MAX_BYTES, identity
from t4panel_write_transfer_services import require_stopped

APPROVED = {'8863203143', '8973044179'}


def load_private(path, limit):
    fd, before = open_credential(path)
    try:
        data = os.read(fd, limit + 1)
        if len(data) != os.fstat(fd).st_size or len(data) > limit or signature(os.fstat(fd)) != before:
            raise ValueError('private input changed or is too large')
        return data
    finally:
        os.close(fd)


def publish(path, data):
    path = Path(path)
    if not path.is_absolute() or path.name in ('', '.', '..'):
        raise ValueError('invalid snapshot path')
    parent = private_root(path.parent, 0)
    directory = os.open(parent, DIR)
    temporary = '.' + path.name + '.tmp'
    fd = None
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=directory)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb', closefd=False) as handle:
            if handle.write(data) != len(data):
                raise OSError('incomplete snapshot write')
            handle.flush()
        os.fsync(fd)
        os.link(temporary, path.name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        os.unlink(temporary, dir_fd=directory)
        os.fsync(directory)
    finally:
        if fd is not None:
            os.close(fd)
        os.close(directory)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('export', 'import'))
    for name in ('bot-id', 'source', 'target', 'operation', 'key-file', 'snapshot'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--epoch', type=int, required=True)
    parser.add_argument('--journal', default='/var/lib/t4panel-agent/write-journal')
    parser.add_argument('--agent-user', default='t4panel-agent')
    args = parser.parse_args(argv)
    if os.geteuid() != 0 or args.bot_id not in APPROVED:
        parser.error('requires root and an approved test bot')
    try:
        user = pwd.getpwnam(args.agent_user)
        if user.pw_uid == 0:
            raise ValueError('agent must be unprivileged')
        key = load_private(args.key_file, 64)
        identity(args.bot_id, args.source, args.target, args.epoch, args.operation, key)
        require_stopped()
        if args.action == 'export':
            data = export_journal(args.journal, user.pw_uid, args.bot_id, args.source, args.target,
                                  args.epoch, args.operation, key)
            publish(args.snapshot, data)
            result = {'botId': args.bot_id, 'exported': True, 'sourceComplete': False, 'safeToActivate': False}
        else:
            data = load_private(args.snapshot, MAX_BYTES)
            result = import_journal(args.journal, user.pw_uid, data, args.bot_id, args.source, args.target,
                                    args.epoch, args.operation, key)
        print(json.dumps(result, separators=(',', ':')))
        return 0
    except Exception:
        print('write journal transfer failed; keep both bots fenced and inspect the protected state', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
