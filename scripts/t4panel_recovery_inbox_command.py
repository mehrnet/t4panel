#!/usr/bin/env python3
"""One-shot pinned-mTLS commands for a recovery set with an inbox."""
import json

from t4panel_backup_transfer_command import network_socket
from t4panel_legacy_transfer_credentials import tls_context
from t4panel_recovery_inbox_tls import receive_set, send_set


def transmit(args, key):
    if not 1 <= args.port <= 65535 or not args.server_name:
        raise ValueError('invalid target address')
    context = tls_context(args.ca, args.certificate, args.private_key, server=False)
    with network_socket(args.address) as connection:
        connection.settimeout(min(args.timeout, 15))
        connection.connect((args.address, args.port))
        with context.wrap_socket(connection, server_hostname=args.server_name) as secure:
            return send_set(secure, args.capture_dir, args.bot_id, args.source, args.target, args.epoch,
                            args.operation, key, args.peer_sha256, timeout=args.timeout)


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
                return receive_set(secure, args.destination_dir, args.bot_id, args.source, args.target, args.epoch,
                                   args.operation, key, args.peer_sha256, timeout=args.timeout)
