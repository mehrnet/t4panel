#!/usr/bin/env python3
"""One-shot pinned-mTLS commands for coordinated closed recovery sets."""
import json

def register(commands, common, network):
    sender = commands.add_parser('send-closed-complete', parents=[common, network])
    sender.add_argument('--capture-dir', required=True)
    sender.add_argument('--server-name', required=True)
    sender.add_argument('--webhook-config-dir', required=True)
    receiver = commands.add_parser('receive-closed-complete', parents=[common, network])
    receiver.add_argument('--destination-dir', required=True)
    receiver.add_argument('--webhook-config-dir', required=True)


def run(args, key):
    from t4panel_backup_transfer_command import network_socket
    from t4panel_legacy_transfer_credentials import tls_context
    from t4panel_recovery_closed_tls import receive_closed, send_closed
    from t4panel_webhook_config import load
    client, _target, _secret, _updates = load(args.bot_id, root=args.webhook_config_dir)
    if not 1 <= args.timeout <= 900:
        raise ValueError('invalid timeout')
    common = (args.bot_id, args.source, args.target, args.epoch, args.operation, key, client._token, args.peer_sha256)
    if args.command == 'send-closed-complete':
        if not 1 <= args.port <= 65535 or not args.server_name:
            raise ValueError('invalid target address')
        context = tls_context(args.ca, args.certificate, args.private_key, server=False)
        with network_socket(args.address) as connection:
            connection.settimeout(min(args.timeout, 15))
            connection.connect((args.address, args.port))
            with context.wrap_socket(connection, server_hostname=args.server_name) as secure:
                return send_closed(secure, args.capture_dir, *common, timeout=args.timeout)
    if not 0 <= args.port <= 65535:
        raise ValueError('invalid listen port')
    context = tls_context(args.ca, args.certificate, args.private_key, server=True)
    with network_socket(args.address) as listener:
        listener.settimeout(args.timeout)
        listener.bind((args.address, args.port))
        listener.listen(1)
        print(json.dumps({'listening': True, 'port': listener.getsockname()[1], 'safeToActivate': False}), flush=True)
        connection, _peer = listener.accept()
        with connection:
            connection.settimeout(min(args.timeout, 15))
            with context.wrap_socket(connection, server_side=True) as secure:
                return receive_closed(secure, args.destination_dir, *common, timeout=args.timeout)
