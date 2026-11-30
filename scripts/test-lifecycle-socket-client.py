#!/usr/bin/env python3
"""Send one bounded lifecycle request through the activated Unix socket."""
import json
import socket
import sys


SOCKET = "/run/t4panel-lifecycle/control.sock"


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: test-lifecycle-socket-client.py ACTION BOT_ID|--empty")
    request = (b"" if sys.argv[2] == "--empty" else
               json.dumps({"action": sys.argv[1], "botId": sys.argv[2]},
                          separators=(",", ":")).encode() + b"\n")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(350)
        connection.connect(SOCKET)
        connection.sendall(request)
        connection.shutdown(socket.SHUT_WR)
        response = bytearray()
        while len(response) <= 8192:
            try:
                chunk = connection.recv(8193 - len(response))
            except ConnectionResetError:
                if response:
                    raise
                print('{"ok":false,"error":"connection_closed"}')
                return
            if not chunk:
                break
            response.extend(chunk)
    if len(response) > 8192:
        raise SystemExit("lifecycle response exceeded limit")
    if not response:
        print('{"ok":false,"error":"connection_closed"}')
        return
    print(json.dumps(json.loads(response), separators=(",", ":")))


if __name__ == "__main__":
    main()
