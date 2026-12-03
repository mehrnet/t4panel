#!/usr/bin/env python3
"""Bounded pinned-mTLS framing helpers; callers bound the TLS handshake."""
import hashlib
import hmac
import os
import re
import ssl
import stat
import struct
import time

HASH = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)


def peer(sock, expected):
    if (not isinstance(sock, ssl.SSLSocket) or sock.context.verify_mode != ssl.CERT_REQUIRED
            or not isinstance(expected, str) or not HASH.fullmatch(expected)):
        raise ValueError('authenticated TLS and pinned peer are required')
    certificate = sock.getpeercert(binary_form=True)
    if not certificate or not hmac.compare_digest(hashlib.sha256(certificate).hexdigest(), expected):
        raise ValueError('TLS peer identity mismatch')


def deadline(timeout):
    if type(timeout) not in (int, float) or not 1 <= timeout <= 900:
        raise ValueError('invalid transfer timeout')
    return time.monotonic() + timeout


def _timeout(sock, until):
    remaining = until - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('snapshot transfer timed out')
    sock.settimeout(min(remaining, 15))


def receive(sock, count, until):
    data = bytearray()
    while len(data) < count:
        _timeout(sock, until)
        chunk = sock.recv(min(count - len(data), 1024 * 1024))
        if not chunk:
            raise EOFError('snapshot transfer interrupted')
        data.extend(chunk)
    return bytes(data)


def send(sock, data, until):
    view = memoryview(data)
    while view:
        _timeout(sock, until)
        count = sock.send(view)
        if count <= 0:
            raise EOFError('snapshot transfer interrupted')
        view = view[count:]


def send_file(sock, path, owner, limit, until):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > limit):
            raise ValueError('unsafe or oversized snapshot file')
        send(sock, struct.pack('!Q', info.st_size), until)
        remaining = info.st_size
        while remaining:
            chunk = os.read(descriptor, min(remaining, 1024 * 1024))
            if not chunk:
                raise EOFError('snapshot changed during transfer')
            send(sock, chunk, until)
            remaining -= len(chunk)
    finally:
        os.close(descriptor)


def receive_file(sock, path, limit, until):
    size = struct.unpack('!Q', receive(sock, 8, until))[0]
    if size > limit:
        raise ValueError('snapshot file exceeds transfer limit')
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    completed = False
    try:
        remaining = size
        while remaining:
            content = receive(sock, min(remaining, 1024 * 1024), until)
            view = memoryview(content)
            while view:
                written = os.write(descriptor, view)
                if written <= 0:
                    raise OSError('incomplete snapshot write')
                view = view[written:]
            remaining -= len(content)
        os.fsync(descriptor)
        completed = True
    finally:
        os.close(descriptor)
        if not completed:
            os.unlink(path)
