#!/usr/bin/env python3
"""Isolated FastCGI POST transport for a single bot update."""
import json
import ipaddress
import os
from pathlib import Path
import re
import socket
import stat
import struct
import time
from urllib.parse import urlencode

from t4panel_fastcgi import _length, _record
from t4panel_lifecycle import checked_bot
from t4panel_local_webhook import SECRET
from t4panel_update_store import MAX_PAYLOAD

MAX_REPLY = 1024 * 1024


class DeliveryUnavailable(RuntimeError):
    """The FPM connection could not be opened; no request was sent."""


class DeliveryUnknown(RuntimeError):
    """Execution may have started, but its final outcome is unknown."""


def _trusted_directory(path, owner):
    info = path.lstat()
    if (not path.is_absolute() or not stat.S_ISDIR(info.st_mode) or info.st_uid != owner
            or info.st_mode & 0o022 or os.path.realpath(path) != str(path)):
        raise ValueError('invalid bot runtime root')


def validate_script(relative):
    if (not isinstance(relative, str) or not relative
            or any(ord(char) < 32 or ord(char) == 127 for char in relative)):
        raise ValueError('invalid bot webhook script')
    path = Path(relative)
    if path.is_absolute() or path.suffix != '.php' or any(part in ('..', '.') for part in path.parts):
        raise ValueError('invalid bot webhook script')
    return path


def _paths(bot, tree_root, socket_root, relative, owner):
    checked_bot(bot)
    path = validate_script(relative)
    root = Path(tree_root)
    sockets = Path(socket_root)
    _trusted_directory(root, owner)
    _trusted_directory(sockets, owner)
    tree = root / bot
    if not tree.is_dir() or os.path.realpath(tree) != str(tree):
        raise ValueError('invalid bot working tree')
    script = (tree / path).resolve(strict=True)
    if not script.is_relative_to(tree) or not script.is_file() or script.suffix != '.php':
        raise ValueError('webhook script is outside the bot tree')
    endpoint = sockets / ('t4panel-' + bot) / 'web.sock'
    _trusted_directory(endpoint.parent, owner)
    try:
        info = endpoint.lstat()
    except FileNotFoundError:
        raise DeliveryUnavailable('bot FPM is unavailable') from None
    if not stat.S_ISSOCK(info.st_mode) or os.path.realpath(endpoint) != str(endpoint):
        raise ValueError('invalid bot FPM socket')
    return script, endpoint


def _params(script, relative, body, host, secret_token, remote_addr, query):
    script_name = '/' + relative.lstrip('/')
    uri = script_name + ('?' + query if query else '')
    params = {'GATEWAY_INTERFACE': 'CGI/1.1', 'REQUEST_METHOD': 'POST',
              'SERVER_PROTOCOL': 'HTTP/1.1', 'REDIRECT_STATUS': '200',
              'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(body)),
              'REQUEST_URI': uri, 'SCRIPT_NAME': script_name, 'SCRIPT_FILENAME': str(script),
              'QUERY_STRING': query, 'REMOTE_ADDR': remote_addr, 'HTTPS': 'on',
              'HTTP_HOST': host, 'SERVER_NAME': host.split(':', 1)[0]}
    if secret_token is not None:
        params['HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN'] = secret_token
    encoded = bytearray()
    for key, value in params.items():
        name, item = key.encode(), value.encode()
        encoded.extend(_length(len(name)) + _length(len(item)) + name + item)
    return bytes(encoded)


def _deadline(connection, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('FastCGI deadline exceeded')
    connection.settimeout(remaining)


def _read(connection, size, deadline):
    output = bytearray()
    while len(output) < size:
        _deadline(connection, deadline)
        chunk = connection.recv(size - len(output))
        if not chunk:
            raise OSError('incomplete FastCGI response')
        output.extend(chunk)
    return bytes(output)


def _response(connection, deadline):
    output = bytearray()
    received = 0
    while True:
        version, kind, request_id, length, padding, _ = struct.unpack('!BBHHBB', _read(connection, 8, deadline))
        if version != 1 or request_id != 1:
            raise DeliveryUnknown('invalid FastCGI response')
        received += length
        if received > MAX_REPLY:
            raise DeliveryUnknown('FastCGI response exceeds limit')
        data = _read(connection, length + padding, deadline)[:length]
        if kind == 6:
            output.extend(data)
            if len(output) > MAX_REPLY:
                raise DeliveryUnknown('FastCGI response exceeds limit')
        elif kind == 3:
            if len(data) != 8 or struct.unpack('!IB3s', data)[:2] != (0, 0):
                raise DeliveryUnknown('FastCGI execution did not finish normally')
            break
    head, separator, _body = bytes(output).partition(b'\r\n\r\n')
    if not separator:
        raise DeliveryUnknown('FastCGI response headers are incomplete')
    status = 200
    for line in head.split(b'\r\n'):
        if line.lower().startswith(b'status:'):
            value = line.split(b':', 1)[1].strip().split(b' ', 1)[0]
            if len(value) != 3 or not value.isdigit():
                raise DeliveryUnknown('invalid FastCGI status')
            status = int(value)
    return status


def validate_context(host, secret_token, remote_addr, query_params):
    if (not isinstance(host, str) or len(host) > 259
            or not re.fullmatch(r'[A-Za-z0-9.-]+(?::[0-9]{1,5})?', host, re.ASCII)):
        raise ValueError('invalid bot host')
    if ':' in host and not 1 <= int(host.rsplit(':', 1)[1]) <= 65535:
        raise ValueError('invalid bot host')
    hostname = host.split(':', 1)[0]
    if (len(hostname) > 253 or any(not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?',
                                                     label, re.ASCII) for label in hostname.split('.'))):
        raise ValueError('invalid bot host')
    if secret_token is not None and (not isinstance(secret_token, str) or not SECRET.fullmatch(secret_token)):
        raise ValueError('invalid webhook secret')
    if not isinstance(remote_addr, str):
        raise ValueError('invalid webhook delivery address')
    try:
        remote_addr = str(ipaddress.ip_address(remote_addr))
    except ValueError:
        raise ValueError('invalid webhook delivery address') from None
    if (query_params is not None and (not isinstance(query_params, dict) or len(query_params) > 16
            or any(not isinstance(key, str) or not isinstance(value, str) or len(key) > 256 or len(value) > 4096
                   for key, value in query_params.items()))):
        raise ValueError('invalid webhook delivery query')
    query = urlencode(query_params or {})
    if len(query) > 4096:
        raise ValueError('webhook delivery query exceeds limit')
    return remote_addr, query


def post(bot, tree_root, socket_root, relative, update, *, timeout=30,
         host='localhost', secret_token=None, remote_addr='127.0.0.1', query_params=None, owner=0):
    """Return the HTTP status; unavailable and ambiguous deliveries raise separately."""
    script, endpoint = _paths(bot, tree_root, socket_root, relative, owner)
    body = json.dumps(update, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if (not isinstance(update, dict) or type(update.get('update_id')) is not int
            or not 0 <= update['update_id'] <= 9223372036854775807 or len(body) > MAX_PAYLOAD):
        raise ValueError('invalid update payload')
    if type(timeout) not in (int, float) or not 0 < timeout <= 300:
        raise ValueError('invalid delivery timeout')
    remote_addr, query = validate_context(host, secret_token, remote_addr, query_params)
    params = _params(script, relative, body, host, secret_token, remote_addr, query)
    if len(params) > 65535:
        raise ValueError('FastCGI parameters exceed limit')
    deadline = time.monotonic() + timeout
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        try:
            _deadline(connection, deadline)
            connection.connect(str(endpoint))
        except OSError:
            raise DeliveryUnavailable('bot FPM is unavailable') from None
        try:
            begin = struct.pack('!HB5s', 1, 0, bytes(5))
            _deadline(connection, deadline)
            connection.sendall(_record(1, begin) + _record(4, params) + _record(4, b''))
            for offset in range(0, len(body), 65535):
                _deadline(connection, deadline)
                connection.sendall(_record(5, body[offset:offset + 65535]))
            _deadline(connection, deadline)
            connection.sendall(_record(5, b''))
            return _response(connection, deadline)
        except (OSError, EOFError, struct.error):
            raise DeliveryUnknown('bot FPM delivery outcome is unknown') from None
