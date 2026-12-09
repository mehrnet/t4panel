#!/usr/bin/env python3
"""Test local Bot API bridging against a synthetic loopback upstream."""
import http.client
import http.server
import json
from pathlib import Path
import socket
import tempfile
from threading import Thread
from urllib.parse import urlsplit

from t4panel_telegram_proxy import Server

BOT = "8863203143:" + "A" * 32
PEER = "8973044179:" + "B" * 32
KEY = b"K" * 32


class Upstream(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _format, *_args):
        pass

    def body(self):
        if self.headers.get("Transfer-Encoding") != "chunked":
            return self.rfile.read(int(self.headers.get("Content-Length", "0")))
        result = bytearray()
        while True:
            length = int(self.rfile.readline().strip(), 16)
            if not length:
                assert self.rfile.readline() == b"\r\n"
                return bytes(result)
            result.extend(self.rfile.read(length))
            assert self.rfile.read(2) == b"\r\n"

    def respond(self):
        payload = self.body()
        self.server.requests.append((self.command, self.path, payload))
        path = urlsplit(self.path).path
        if path.lower().endswith("/getfile"):
            filename = (self.server.root / BOT / "photos" / "one.jpg")
            if "invalid" in self.path:
                filename = self.server.root / PEER / "photos" / "one.jpg"
            result = {"ok": True, "result": {"file_path": str(filename), "file_size": 7}}
        else:
            result = {"ok": True, "result": {"bytes": len(payload)}}
        data = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_GET = respond
    do_POST = respond
    do_HEAD = respond


def request(port, method, path, body=None, headers=None, *, encode_chunked=False):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers or {}, encode_chunked=encode_chunked)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def exercise(port, upstream):
    status, data = request(port, "GET", "/bot" + BOT + "/getFile?file_id=123")
    assert status == 200
    capability = json.loads(data)["result"]["file_path"]
    assert capability.startswith("t4panel-file-v1/") and BOT not in data.decode()
    path = "/file/bot" + BOT + "/" + capability
    assert request(port, "GET", path) == (200, b"picture")
    assert request(port, "HEAD", path) == (200, b"")
    assert request(port, "GET", path.replace(BOT, PEER))[0] == 404
    assert request(port, "GET", path + "A")[0] == 404
    assert request(port, "GET", "/file/bot" + BOT + "/../../etc/passwd")[0] == 404
    assert request(port, "GET", "/bot" + BOT + "/getFile?invalid=1")[0] == 502
    body = b"x" * (200 * 1024)
    status, data = request(port, "POST", "/bot" + BOT + "/sendDocument", body,
                           {"Content-Type": "application/octet-stream"})
    assert status == 200 and json.loads(data)["result"]["bytes"] == len(body)
    assert upstream.requests[-1][2] == body
    chunks = [b"abc", b"defgh"]
    status, data = request(port, "POST", "/bot" + BOT + "/sendDocument", iter(chunks),
                           encode_chunked=True)
    assert status == 200 and json.loads(data)["result"]["bytes"] == 8
    assert upstream.requests[-1][2] == b"abcdefgh"
    before = len(upstream.requests)
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(b"POST /bot/test HTTP/1.1\r\nHost: local\r\nContent-Length: 1\r\n"
                     b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n")
        assert b"502" in conn.recv(1024)
    assert len(upstream.requests) == before


def run():
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        (root / BOT / "photos").mkdir(parents=True)
        (root / BOT / "photos" / "one.jpg").write_bytes(b"picture")
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as upstream:
            upstream.requests, upstream.root = [], root
            worker = Thread(target=upstream.serve_forever, daemon=True)
            worker.start()
            try:
                with Server(("127.0.0.1", 0), upstream.server_port, root, KEY) as proxy:
                    runner = Thread(target=proxy.serve_forever, daemon=True)
                    runner.start()
                    try:
                        exercise(proxy.server_port, upstream)
                    finally:
                        proxy.shutdown()
                        runner.join()
            finally:
                upstream.shutdown()
                worker.join()
    print("Telegram local HTTP bridge checks passed")


if __name__ == "__main__":
    run()
