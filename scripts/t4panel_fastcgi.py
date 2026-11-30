"""Small FastCGI client used for local FPM health probes and CI fixtures."""
import socket
import struct


def _record(kind, payload):
    padding = (-len(payload)) % 8
    return (struct.pack("!BBHHBB", 1, kind, 1, len(payload), padding, 0)
            + payload + bytes(padding))


def _length(value):
    return bytes([value]) if value < 128 else struct.pack("!I", value | 0x80000000)


def _recv(connection, size):
    output = bytearray()
    while len(output) < size:
        chunk = connection.recv(size - len(output))
        if not chunk:
            raise OSError("FastCGI closed an incomplete response")
        output.extend(chunk)
    return bytes(output)


def request(socket_path, request_path, script_filename=None, timeout=3):
    """Send one GET request; return its FastCGI stdout bytes."""
    params = {
        "GATEWAY_INTERFACE": "CGI/1.1", "REQUEST_METHOD": "GET",
        "SERVER_PROTOCOL": "HTTP/1.1", "REDIRECT_STATUS": "200",
        "REQUEST_URI": request_path, "SCRIPT_NAME": request_path,
        "SCRIPT_FILENAME": script_filename or request_path, "QUERY_STRING": "",
    }
    body = bytearray()
    for name, value in params.items():
        key, item = name.encode(), value.encode()
        body.extend(_length(len(key)) + _length(len(item)) + key + item)
    begin = struct.pack("!HB5s", 1, 0, bytes(5))
    payload = (_record(1, begin) + _record(4, bytes(body)) + _record(4, b"")
               + _record(5, b""))
    output = bytearray()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        connection.connect(str(socket_path))
        connection.sendall(payload)
        while True:
            header = _recv(connection, 8)
            _, kind, _, length, padding, _ = struct.unpack("!BBHHBB", header)
            data = _recv(connection, length + padding)
            if kind == 6:
                output.extend(data[:length])
            elif kind == 3:
                return bytes(output)
