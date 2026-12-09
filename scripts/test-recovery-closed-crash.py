#!/usr/bin/env python3
"""Kill an isolated closed recovery receiver at a publication boundary."""
import json
import os
import socket
import sys

from t4panel_legacy_transfer_credentials import tls_context
from t4panel_recovery_closed_tls import receive_closed

BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY = '8863203143', 'pizza', 'pasta', 2, 'c' * 32, b'k' * 32
TOKEN = BOT + ':' + 'A' * 24


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 7:
        raise RuntimeError('requires an isolated root CI runner')
    destination, ca, certificate, private_key, pin, stop = sys.argv[1:]
    context = tls_context(ca, certificate, private_key, server=True)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(15)
        print(json.dumps({'port': listener.getsockname()[1]}), flush=True)
        connection, _address = listener.accept()
        with connection:
            connection.settimeout(10)
            with context.wrap_socket(connection, server_side=True) as secure:
                def fault(stage):
                    if stage == stop:
                        os._exit(73)
                receive_closed(secure, destination, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, TOKEN, pin,
                               timeout=10, fault=fault)
    raise AssertionError('requested crash boundary was not reached')


if __name__ == '__main__':
    main()
