"""Bounded HTTP streaming for the local Telegram compatibility proxy."""
import http.client

CHUNK = 64 * 1024
MAX_BODY = 2100 * 1024 * 1024
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
       "te", "trailer", "transfer-encoding", "upgrade"}


def framing(headers, max_body=MAX_BODY):
    lengths, encodings = headers.get_all("Content-Length", []), headers.get_all("Transfer-Encoding", [])
    if len(lengths) > 1 or len(encodings) > 1 or (lengths and encodings):
        raise ValueError("ambiguous request framing")
    if encodings:
        if encodings[0].lower().strip() != "chunked":
            raise ValueError("unsupported transfer encoding")
        return "chunked", None
    if not lengths:
        return "length", 0
    value = lengths[0]
    if not value.isascii() or not value.isdecimal() or len(value) > 12:
        raise ValueError("invalid content length")
    length = int(value)
    if length > max_body:
        raise ValueError("request body too large")
    return "length", length


def copy_exact(reader, send, length):
    while length:
        piece = reader.read(min(CHUNK, length))
        if not piece:
            raise EOFError("incomplete request body")
        send(piece)
        length -= len(piece)


def copy_chunks(reader, send, max_body=MAX_BODY):
    total = 0
    while True:
        line = reader.readline(128)
        if not line.endswith(b"\r\n") or not 1 <= len(line) - 2 <= 16:
            raise ValueError("invalid chunk")
        number = line[:-2]
        if any(c not in b"0123456789abcdefABCDEF" for c in number):
            raise ValueError("invalid chunk")
        size = int(number, 16)
        total += size
        if total > max_body:
            raise ValueError("request body too large")
        send(f"{size:x}\r\n".encode())
        if size == 0:
            if reader.readline(3) != b"\r\n":
                raise ValueError("request trailers are not supported")
            send(b"\r\n")
            return
        copy_exact(reader, send, size)
        if reader.read(2) != b"\r\n":
            raise ValueError("invalid chunk ending")
        send(b"\r\n")


def start_upstream(handler, port, max_body=MAX_BODY):
    mode, length = framing(handler.headers, max_body)
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=90)
    try:
        connection.putrequest(handler.command, handler.path, skip_host=True, skip_accept_encoding=True)
        extra_hop = {x.strip().lower() for h in handler.headers.get_all("Connection", []) for x in h.split(",")}
        for name, value in handler.headers.items():
            if name.lower() not in HOP | extra_hop | {"content-length", "accept-encoding", "expect"}:
                connection.putheader(name, value)
        connection.putheader("Connection", "close")
        connection.putheader("Accept-Encoding", "identity")
        connection.putheader("Transfer-Encoding" if mode == "chunked" else "Content-Length",
                             "chunked" if mode == "chunked" else str(length))
        connection.endheaders()
        if mode == "chunked":
            copy_chunks(handler.rfile, connection.send, max_body)
        else:
            copy_exact(handler.rfile, connection.send, length)
        return connection
    except BaseException:
        connection.close()
        raise


def response_headers(handler, response, length=None):
    handler.send_response(response.status)
    extra_hop = {x.strip().lower() for h in response.headers.get_all("Connection", []) for x in h.split(",")}
    for name, value in response.headers.items():
        if name.lower() not in HOP | extra_hop | {"content-length"}:
            handler.send_header(name, value)
    actual_length = length if length is not None else response.getheader("Content-Length")
    if actual_length is not None:
        handler.send_header("Content-Length", str(actual_length))
    handler.send_header("Connection", "close")
    handler.end_headers()
