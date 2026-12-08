#!/usr/bin/env python3
"""Bounded FastCGI request to a local, already verified test-bot pool."""
import socket
import struct
import time

from t4panel_fastcgi import _length, _record


def read(connection, size, deadline):
    data = bytearray()
    while len(data) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('FPM response timed out')
        connection.settimeout(remaining)
        chunk = connection.recv(size - len(data))
        if not chunk:
            raise RuntimeError('incomplete FPM response')
        data.extend(chunk)
    return bytes(data)


def call(socket_path, filename, body=None):
    if body is not None and (not isinstance(body, bytes) or len(body) > 8192):
        raise ValueError('invalid FPM request body')
    params = {'GATEWAY_INTERFACE': 'CGI/1.1', 'REQUEST_METHOD': 'POST' if body is not None else 'GET',
              'SERVER_PROTOCOL': 'HTTP/1.1',
              'REDIRECT_STATUS': '200', 'REQUEST_URI': '/t4panel-opcache-probe',
              'SCRIPT_NAME': '/t4panel-opcache-probe.php', 'SCRIPT_FILENAME': str(filename), 'QUERY_STRING': ''}
    if body is not None:
        params.update({'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(body))})
    encoded = bytearray()
    for key, value in params.items():
        name, item = key.encode(), value.encode()
        encoded.extend(_length(len(name)) + _length(len(item)) + name + item)
    payload = (_record(1, struct.pack('!HB5s', 1, 0, bytes(5))) + _record(4, bytes(encoded))
               + _record(4, b'') + (_record(5, body) if body else b'') + _record(5, b''))
    output, errors, received = bytearray(), bytearray(), 0
    deadline = time.monotonic() + 5
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(5)
        connection.connect(str(socket_path))
        connection.sendall(payload)
        for _ in range(256):
            version, kind, request, length, padding, _ = struct.unpack('!BBHHBB', read(connection, 8, deadline))
            received += length + padding
            if version != 1 or request != 1 or received > 16384:
                raise RuntimeError('invalid FPM response')
            body = read(connection, length + padding, deadline)[:length]
            if kind == 6:
                output.extend(body)
            elif kind == 7:
                errors.extend(body)
            elif kind == 3:
                if len(body) != 8 or struct.unpack('!IB3s', body)[:2] != (0, 0):
                    raise RuntimeError('FPM request did not complete')
                break
            else:
                raise RuntimeError('unexpected FPM record')
        else:
            raise RuntimeError('too many FPM records')
    head, separator, content = bytes(output).partition(b'\r\n\r\n')
    if not separator or errors or any(line.lower().startswith(b'status:') for line in head.split(b'\r\n')):
        raise RuntimeError('FPM request was rejected')
    return content
