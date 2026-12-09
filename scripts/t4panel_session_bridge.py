#!/usr/bin/env python3
"""Relay short-lived legacy sessions for bots moved to this zone."""
import argparse
import http.client
import http.server
import os
import threading
from urllib.parse import urlsplit

from t4panel_session_bridge_auth import load, translate
from t4panel_telegram_http import CHUNK, response_headers, start_upstream

MAX_BODY = 15_000_000
RESOURCES = frozenset(("files", "download", "database", "php", "router", "git"))


def permitted_path(path, bot):
    if path == "/v1/session/refresh":
        return True
    parts = path.split("/")
    return len(parts) >= 4 and parts[1] == "v1" and parts[2] in RESOURCES and parts[3] == bot


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, upstream, mappings, *, concurrency=32):
        if address[0] != "127.0.0.1" or not 1 <= concurrency <= 128:
            raise ValueError("session bridge requires loopback and bounded concurrency")
        super().__init__(address, Handler)
        self.upstream, self.mappings = upstream, mappings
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

    def handle_error(self, _request, _client_address):
        pass


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _format, *_args):
        pass

    def send_response(self, code, message=None):
        self.response_started = True
        super().send_response(code, message)

    def fail(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def handle_request(self):
        self.close_connection = True
        self.connection.settimeout(90)
        self.response_started = False
        connection = None
        try:
            parsed = urlsplit(self.path)
            if parsed.scheme or parsed.netloc or parsed.fragment:
                self.fail(400)
                return
            auth = self.headers.get_all("Authorization", [])
            if len(auth) != 1 or not auth[0].startswith("Bearer "):
                self.fail(401)
                return
            bot, token = translate(auth[0][7:], self.server.mappings)
            if not permitted_path(parsed.path, bot):
                self.fail(404)
                return
            self.headers.replace_header("Authorization", "Bearer " + token)
            connection = start_upstream(self, self.server.upstream, MAX_BODY)
            response = connection.getresponse()
            response_headers(self, response)
            if self.command != "HEAD":
                while chunk := response.read(CHUNK):
                    self.wfile.write(chunk)
        except ValueError:
            if not self.response_started:
                self.fail(401)
        except (OSError, http.client.HTTPException):
            if not self.response_started:
                self.fail(502)
        finally:
            if connection is not None:
                connection.close()

    do_GET = handle_request
    do_HEAD = handle_request
    do_POST = handle_request
    do_PUT = handle_request
    do_DELETE = handle_request
    do_PATCH = handle_request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=7312)
    parser.add_argument("--upstream-port", type=int, default=7310)
    parser.add_argument("--config", default=os.path.join(os.environ.get("CREDENTIALS_DIRECTORY", ""), "mappings"))
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 1 <= args.upstream_port <= 65535:
        parser.error("invalid port")
    with Server(("127.0.0.1", args.port), args.upstream_port, load(args.config)) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
