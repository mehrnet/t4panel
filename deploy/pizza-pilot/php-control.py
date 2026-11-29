#!/usr/bin/python3
"""Socket-activated, single-bot PHP switch bridge."""
import os
import pwd
import socket
import struct
import subprocess
import sys

sock = socket.socket(fileno=0)
_, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
if uid != pwd.getpwnam('t8panel-agent').pw_uid:
    sys.exit(1)
sock.settimeout(5)
try:
    request = sock.recv(32)
    if request not in (b'7.4\n', b'8.1\n', b'8.2\n', b'8.3\n', b'8.4\n', b'8.5\n', b'8.6\n'):
        sock.sendall(b'invalid\n')
        sys.exit(1)
    result = subprocess.run(['/usr/local/libexec/t4panel-8863203143-set-php', request.decode().strip()],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=90, check=False)
    response = {0: b'ok\n', 3: b'unavailable\n', 4: b'busy\n'}.get(result.returncode, b'failed\n')
    sock.sendall(response)
except (OSError, subprocess.TimeoutExpired):
    sys.exit(1)
