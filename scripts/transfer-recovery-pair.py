#!/usr/bin/env python3
"""Transfer or verify a test bot's offline recovery set without activation."""
import argparse
import grp
import json
import os
import pwd
import sys

from t4panel_backup_transfer_auth import identity
from t4panel_backup_transfer_command import network_socket, read_key
from t4panel_legacy_transfer_credentials import open_credential, signature, tls_context
from t4panel_live_recovery import capture_live
from t4panel_recovery_capture import capture, verify_capture
from t4panel_recovery_pair import make
from t4panel_recovery_pair_tls import receive_pair, send_pair, verify_stored
from t4panel_recovery_identity_apply import MissingRecoveryCapabilities
from t4panel_write_transfer import import_journal
from t4panel_write_transfer_format import MAX_BYTES
from t4panel_write_transfer_services import require_stopped

APPROVED = {'8863203143', '8973044179'}


def load_snapshot(path):
    descriptor, before = open_credential(path)
    try:
        data = os.read(descriptor, MAX_BYTES + 1)
        if len(data) != os.fstat(descriptor).st_size or signature(os.fstat(descriptor)) != before:
            raise ValueError('snapshot changed while reading')
        if not data or len(data) > MAX_BYTES:
            raise ValueError('invalid snapshot size')
        return data
    finally:
        os.close(descriptor)


def transmit(args, key):
    if not 1 <= args.port <= 65535 or not args.server_name:
        raise ValueError('invalid target address')
    if args.capture_dir and not args.bundle_dir and not args.journal_snapshot:
        snapshot, prepared = verify_capture(args.capture_dir, args.bot_id, args.source, args.target,
                                             args.epoch, args.operation, key)
        bundle = os.path.join(args.capture_dir, 'backup')
    elif not args.capture_dir and args.bundle_dir and args.journal_snapshot:
        snapshot = load_snapshot(args.journal_snapshot)
        prepared = make(args.bundle_dir, snapshot, args.bot_id, args.source, args.target, args.epoch, args.operation, key)
        bundle = args.bundle_dir
    else:
        raise ValueError('specify a capture or both a backup and journal snapshot')
    context = tls_context(args.ca, args.certificate, args.private_key, server=False)
    with network_socket(args.address) as connection:
        connection.settimeout(min(args.timeout, 15))
        connection.connect((args.address, args.port))
        with context.wrap_socket(connection, server_hostname=args.server_name) as secure:
            return send_pair(secure, bundle, snapshot, args.bot_id, args.source, args.target,
                             args.epoch, args.operation, key, args.peer_sha256, timeout=args.timeout, prepared=prepared)


def receive(args, key):
    if not 0 <= args.port <= 65535:
        raise ValueError('invalid listen port')
    context = tls_context(args.ca, args.certificate, args.private_key, server=True)
    with network_socket(args.address) as listener:
        listener.settimeout(args.timeout)
        listener.bind((args.address, args.port))
        listener.listen(1)
        print(json.dumps({'listening': True, 'port': listener.getsockname()[1], 'safeToActivate': False}), flush=True)
        connection, _peer_address = listener.accept()
        with connection:
            connection.settimeout(min(args.timeout, 15))
            with context.wrap_socket(connection, server_side=True) as secure:
                return receive_pair(secure, args.destination_dir, args.bot_id, args.source, args.target,
                                    args.epoch, args.operation, key, args.peer_sha256, timeout=args.timeout)


def inspect(args, key):
    result, snapshot = verify_stored(args.destination_dir, args.bot_id, args.source, args.target,
                                     args.epoch, args.operation, key)
    if args.command == 'verify':
        return result
    user = pwd.getpwnam(args.agent_user)
    if user.pw_uid == 0:
        raise ValueError('agent must be unprivileged')
    require_stopped()
    return import_journal(args.journal, user.pw_uid, snapshot, args.bot_id, args.source, args.target,
                          args.epoch, args.operation, key)


def capture_source(args):
    user = pwd.getpwnam(args.agent_user)
    if user.pw_uid == 0:
        raise ValueError('agent must be unprivileged')
    require_stopped()
    return capture(args.bot_id, args.source, args.target, args.epoch, args.operation, args.key_file,
                   args.journal, user.pw_uid, args.worktree, args.database, args.database_credentials, args.destination)


def capture_running(args):
    user = pwd.getpwnam(args.agent_user)
    if user.pw_uid == 0:
        raise ValueError('agent must be unprivileged')
    return capture_live(args.bot_id, args.source, args.target, args.epoch, args.operation, args.key_file,
                        args.journal, user.pw_uid, args.worktree, args.database, args.database_credentials,
                        args.destination, unit=args.agent_unit, expected_agent=args.agent_sha256, fences=args.fences)


def capture_coordinated(args):
    import importlib.util
    from pathlib import Path
    from t4panel_coordinated_recovery import capture_stopped
    from t4panel_lifecycle import Manager, Readiness
    user = pwd.getpwnam(args.agent_user)
    if user.pw_uid == 0:
        raise ValueError('agent must be unprivileged')
    path = Path(__file__).with_name('public-router-readiness.py')
    spec = importlib.util.spec_from_file_location('t4panel_recovery_readiness', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = module.load_inventory().checked_config(module.CONFIG)
    manager = Manager(Readiness(module, config))
    operation = capture_stopped
    if args.command == 'capture-with-inbox':
        from t4panel_recovery_inbox import capture_with_inbox
        operation = capture_with_inbox
    extra = {}
    if args.command == 'capture-coordinated-complete':
        from t4panel_recovery_closed_capture import capture as capture_complete
        operation = capture_complete
        extra = {'telegram_source': args.telegram_source, 'service_uid': pwd.getpwnam(args.telegram_user).pw_uid,
                 'service_gid': grp.getgrnam(args.telegram_group).gr_gid, 'config_root': args.webhook_config_dir,
                 'session_root': args.session_root, 'session_seals': args.session_seals}
    return operation(manager, args.bot_id, args.source, args.target, args.epoch, args.operation,
                     args.key_file, args.journal, user.pw_uid, args.worktree, args.database,
                     args.database_credentials, args.destination, unit=args.agent_unit,
                     expected_agent=args.agent_sha256, fences=args.fences, gate_root=args.gate_root,
                     inbox_root=args.inbox_root, epoch_root=args.epoch_root, **extra)


def argument_parser():
    common = argparse.ArgumentParser(add_help=False)
    for name in ('bot-id', 'source', 'target', 'operation', 'key-file'):
        common.add_argument('--' + name, required=True)
    common.add_argument('--epoch', type=int, required=True)
    network = argparse.ArgumentParser(add_help=False)
    for name in ('ca', 'certificate', 'private-key', 'peer-sha256', 'address'):
        network.add_argument('--' + name, required=True)
    network.add_argument('--port', type=int, required=True)
    network.add_argument('--timeout', type=int, default=300)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    sender = commands.add_parser('send', parents=[common, network])
    sender.add_argument('--server-name', required=True)
    sender.add_argument('--capture-dir')
    sender.add_argument('--bundle-dir')
    sender.add_argument('--journal-snapshot')
    receiver = commands.add_parser('receive', parents=[common, network])
    receiver.add_argument('--destination-dir', required=True)
    full_sender = commands.add_parser('send-with-inbox', parents=[common, network])
    full_sender.add_argument('--server-name', required=True)
    full_sender.add_argument('--capture-dir', required=True)
    full_receiver = commands.add_parser('receive-with-inbox', parents=[common, network])
    full_receiver.add_argument('--destination-dir', required=True)
    from t4panel_recovery_closed_command import register as register_closed
    register_closed(commands, common, network)
    for action in ('capture', 'capture-live', 'capture-coordinated', 'capture-with-inbox', 'capture-coordinated-complete'):
        source = commands.add_parser(action, parents=[common])
        for name in ('journal', 'worktree', 'database', 'database-credentials', 'destination'):
            source.add_argument('--' + name, required=True)
        source.add_argument('--agent-user', default='t4panel-agent')
        if action != 'capture':
            source.add_argument('--agent-unit', choices=('t4panel-agent.service', 't8panel-agent.service'), required=True)
            source.add_argument('--agent-sha256', required=True)
            source.add_argument('--fences', required=True)
        if action in ('capture-coordinated', 'capture-with-inbox', 'capture-coordinated-complete'):
            for name in ('gate-root', 'inbox-root', 'epoch-root'):
                source.add_argument('--' + name, required=True)
        if action == 'capture-coordinated-complete':
            for name in ('telegram-source', 'telegram-user', 'telegram-group', 'webhook-config-dir'):
                source.add_argument('--' + name, required=True)
            source.add_argument('--session-root')
            source.add_argument('--session-seals')
    verify_source = commands.add_parser('verify-capture', parents=[common])
    verify_source.add_argument('--capture-dir', required=True)
    verify_inbox = commands.add_parser('verify-with-inbox', parents=[common])
    verify_inbox.add_argument('--capture-dir', required=True)
    from t4panel_recovery_workspace_command import register
    register(commands, common)
    for action in ('verify', 'import'):
        command = commands.add_parser(action, parents=[common])
        command.add_argument('--destination-dir', required=True)
        if action == 'import':
            command.add_argument('--journal', required=True)
            command.add_argument('--agent-user', default='t4panel-agent')
    return parser


def main(argv=None):
    parser = argument_parser()
    args = parser.parse_args(argv)
    if os.geteuid() != 0 or args.bot_id not in APPROVED:
        parser.error('requires root and an approved test bot')
    try:
        key = read_key(args.key_file)
        identity(args.bot_id, args.source, args.target, args.epoch, args.operation, key)
        if args.command in ('send', 'receive', 'send-with-inbox', 'receive-with-inbox') and not 1 <= args.timeout <= 900:
            raise ValueError('invalid timeout')
        if args.command == 'send':
            result = transmit(args, key)
        elif args.command == 'receive':
            result = receive(args, key)
        elif args.command in ('send-with-inbox', 'receive-with-inbox'):
            from t4panel_recovery_inbox_command import receive as receive_full, transmit as transmit_full
            result = transmit_full(args, key) if args.command == 'send-with-inbox' else receive_full(args, key)
        elif args.command in ('send-closed-complete', 'receive-closed-complete'):
            from t4panel_recovery_closed_command import run as closed_transfer
            result = closed_transfer(args, key)
        elif args.command == 'capture':
            result = capture_source(args)
        elif args.command == 'capture-live':
            result = capture_running(args)
        elif args.command in ('capture-coordinated', 'capture-with-inbox', 'capture-coordinated-complete'):
            result = capture_coordinated(args)
        elif args.command == 'verify-with-inbox':
            from t4panel_recovery_inbox import verify_set
            result = verify_set(args.capture_dir, args.bot_id, args.source, args.target,
                                args.epoch, args.operation, key)
        elif args.command in ('prepare-workspace', 'verify-workspace', 'inspect-workspace',
                              'plan-workspace-identities', 'prepare-mapped-workspace',
                              'verify-mapped-workspace', 'inspect-mapped-workspace', 'check-mapped-target',
                              'prepare-complete-workspace', 'verify-complete-workspace', 'inspect-complete-workspace',
                              'check-complete-target', 'prepare-from-closed', 'verify-coordinated-complete',
                              'apply-session-from-closed', 'apply-session-from-complete'):
            from t4panel_recovery_workspace_command import run
            result = run(args, key)
        elif args.command == 'verify-capture':
            verify_capture(args.capture_dir, args.bot_id, args.source, args.target, args.epoch, args.operation, key)
            result = {'botId': args.bot_id, 'operationId': args.operation, 'verified': True, 'safeToActivate': False}
        else:
            result = inspect(args, key)
        print(json.dumps(result, separators=(',', ':')), flush=True)
        return 0
    except MissingRecoveryCapabilities as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception:
        print('recovery set operation failed; keep both bots fenced and inspect the protected state', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
