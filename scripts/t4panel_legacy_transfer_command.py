#!/usr/bin/env python3
"""Transfer one protected Botsaz capture over pinned mutual TLS, without activation."""
import argparse
import ipaddress
import json
import os
import socket
import sys

from t4panel_legacy_journal_inspect import read_capture_key
from t4panel_legacy_transfer_binding import identity
from t4panel_legacy_transfer_credentials import tls_context
from t4panel_legacy_transfer_tls import receive_bundle, send_bundle


def network_socket(address):
    ip = ipaddress.ip_address(address)
    return socket.socket(socket.AF_INET6 if ip.version == 6 else socket.AF_INET, socket.SOCK_STREAM)


def run_send(args, key, context):
    if not 1 <= args.port <= 65535 or not args.server_name:
        raise ValueError('invalid target address')
    with network_socket(args.address) as connection:
        connection.settimeout(min(args.timeout, 15))
        connection.connect((args.address, args.port))
        with context.wrap_socket(connection, server_hostname=args.server_name) as secure:
            return send_bundle(secure, args.inbox_capture_dir, args.evidence_dir, args.bot_id, args.operation,
                               args.epoch, args.source_generation, key, args.peer_sha256,
                               source=args.source, target=args.target, timeout=args.timeout)


def run_receive(args, key, context):
    if not 0 <= args.port <= 65535:
        raise ValueError('invalid listen port')
    with network_socket(args.address) as listener:
        listener.settimeout(args.timeout)
        listener.bind((args.address, args.port))
        listener.listen(1)
        print(json.dumps({'listening': True, 'port': listener.getsockname()[1], 'safeToActivate': False}), flush=True)
        connection, _peer_address = listener.accept()
        with connection:
            connection.settimeout(min(args.timeout, 15))
            with context.wrap_socket(connection, server_side=True) as secure:
                return receive_bundle(secure, args.destination_dir, args.bot_id, args.operation, args.epoch,
                                      args.source_generation, key, args.peer_sha256,
                                      source=args.source, target=args.target, timeout=args.timeout)


def argument_parser():
    common = argparse.ArgumentParser(add_help=False)
    for name in ('bot-id', 'operation', 'source-generation', 'source', 'target', 'key-file', 'ca', 'certificate',
                 'private-key', 'peer-sha256', 'address'):
        common.add_argument('--' + name, required=True)
    common.add_argument('--epoch', type=int, required=True)
    common.add_argument('--port', type=int, required=True)
    common.add_argument('--timeout', type=int, default=300)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    sender = commands.add_parser('send', parents=[common])
    sender.add_argument('--server-name', required=True)
    sender.add_argument('--inbox-capture-dir', required=True)
    sender.add_argument('--evidence-dir', required=True)
    receiver = commands.add_parser('receive', parents=[common])
    receiver.add_argument('--destination-dir', required=True)
    return parser


def main(argv=None):
    parser = argument_parser()
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error('legacy transfer requires root')
    try:
        if not 1 <= args.timeout <= 900:
            raise ValueError('invalid timeout')
        key = read_capture_key(args.key_file)
        identity(args.bot_id, args.operation, args.epoch, args.source_generation, args.source, args.target, key)
        context = tls_context(args.ca, args.certificate, args.private_key, server=args.command == 'receive')
        result = run_receive(args, key, context) if args.command == 'receive' else run_send(args, key, context)
        print(json.dumps(result, separators=(',', ':')), flush=True)
        return 0
    except Exception:
        print('legacy transfer failed; keep both bots fenced and inspect the protected inputs', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
