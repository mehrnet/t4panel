#!/usr/bin/env python3
"""Loopback-only bridge from the public Telegram API shape to the local API."""
import argparse
import http.client
import http.server
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
from urllib.parse import urlsplit

from t4panel_telegram_files import TOKEN, encode_path, open_file
from t4panel_telegram_http import CHUNK, response_headers, start_upstream

MAX_JSON = 256 * 1024
API_FILE = re.compile(r"^/bot([^/]+)/(?:test/)?getfile/?$", re.IGNORECASE | re.ASCII)
DOWNLOAD = re.compile(r"^/file/bot([^/]+)/(.+)$", re.ASCII)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, upstream, root, key, *, concurrency=64):
        if address[0] != "127.0.0.1" or not 1 <= concurrency <= 256:
            raise ValueError("proxy must use loopback and bounded concurrency")
        super().__init__(address, Handler)
        self.upstream, self.root, self.key = upstream, Path(root), key
        self.slots = threading.BoundedSemaphore(concurrency)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # HTTP paths contain bot tokens; never write request or exception text.
        pass


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def send_response(self, code, message=None):
        self.response_started = True
        super().send_response(code, message)

    def log_message(self, _format, *_args):
        pass

    def fail(self, status):
        body = b'{"ok":false,"description":"local API unavailable"}'
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def download(self, token, capability):
        if self.command not in ("GET", "HEAD"):
            self.fail(405)
            return
        try:
            fd = open_file(self.server.key, token, capability, self.server.root)
        except (OSError, ValueError, UnicodeError):
            self.fail(404)
            return
        with os.fdopen(fd, "rb") as source:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(os.fstat(source.fileno()).st_size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                while chunk := source.read(CHUNK):
                    self.wfile.write(chunk)

    def relay_file_result(self, response, token):
        if response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("unsupported file response encoding")
        data = response.read(MAX_JSON + 1)
        if len(data) > MAX_JSON:
            raise ValueError("file response too large")
        document = json.loads(data)
        if not isinstance(document, dict):
            raise ValueError("invalid file response")
        result = document.get("result")
        if document.get("ok") is True and isinstance(result, dict) and "file_path" in result:
            result["file_path"] = encode_path(self.server.key, token, self.server.root, result["file_path"])
        body = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode()
        response_headers(self, response, len(body))
        self.wfile.write(body)

    def relay(self, path):
        connection = None
        self.response_started = False
        try:
            connection = start_upstream(self, self.server.upstream)
            response = connection.getresponse()
            match = API_FILE.fullmatch(path)
            if (match and TOKEN.fullmatch(match.group(1)) and self.command != "HEAD"
                    and response.status == 200):
                self.relay_file_result(response, match.group(1))
                return
            response_headers(self, response)
            if self.command != "HEAD":
                while chunk := response.read(CHUNK):
                    self.wfile.write(chunk)
        except (OSError, ValueError, UnicodeError, http.client.HTTPException):
            if not self.response_started:
                self.fail(502)
        finally:
            if connection is not None:
                connection.close()

    def handle_request(self):
        self.close_connection = True
        self.connection.settimeout(90)
        try:
            parsed = urlsplit(self.path)
            if parsed.scheme or parsed.netloc or parsed.fragment or not parsed.path.startswith("/"):
                self.fail(400)
                return
            match = DOWNLOAD.fullmatch(parsed.path)
            if match:
                self.download(*match.groups())
            elif parsed.path.startswith("/file/"):
                self.fail(404)
            else:
                self.relay(parsed.path)
        except (OSError, ValueError, UnicodeError):
            pass

    do_GET = handle_request
    do_POST = handle_request
    do_HEAD = handle_request


def read_key(path):
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                or info.st_mode & 0o037 or info.st_size != 32 or info.st_nlink != 1):
            raise ValueError("unsafe signing key")
        key = os.read(fd, 33)
        if len(key) != 32:
            raise ValueError("invalid signing key")
        return key
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=48082)
    parser.add_argument("--upstream-port", type=int, default=48081)
    parser.add_argument("--data-root", default="/var/lib/t4panel-telegram-api/data")
    parser.add_argument("--key", default=os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", ""), "signing-key"))
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 1 <= args.upstream_port <= 65535:
        parser.error("invalid port")
    key = read_key(args.key)
    if len(key) != 32 or secrets.compare_digest(key, bytes(32)):
        parser.error("invalid signing key")
    with Server(("127.0.0.1", args.port), args.upstream_port, args.data_root, key) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
