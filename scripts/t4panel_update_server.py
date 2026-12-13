#!/usr/bin/env python3
"""Bounded loopback webhook receiver candidate; not installed automatically."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import socket
import sqlite3
from threading import BoundedSemaphore, Timer
import time

from t4panel_local_webhook import loopback_host
from t4panel_scheduler_roster import PILOT_BOTS, enrolled_bots
from t4panel_update_ingress import accept, authorize
from t4panel_update_intake import lock as intake_lock, paused
from t4panel_update_identity import IdentityError
from t4panel_update_store import InboxError, MAX_PAYLOAD, UpdateStore

PATH = re.compile(r'/([1-9][0-9]{0,19})\Z', re.ASCII)
HEALTH = re.compile(r'/health/([1-9][0-9]{0,19})\Z', re.ASCII)


def read_body(handler, length, *, clock=time.monotonic):
    deadline = clock() + 10
    body = bytearray()
    while len(body) < length:
        remaining = deadline - clock()
        if remaining <= 0:
            return None
        handler.connection.settimeout(remaining)
        try:
            part = handler.rfile.read1(min(65536, length - len(body)))
        except OSError:
            return None
        if not part:
            return None
        body.extend(part)
    return bytes(body)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, config_root, inbox_root, *, owner=0, concurrency=16,
                 connection_deadline=20, bots=PILOT_BOTS, on_accepted=None):
        host, port = address
        if loopback_host(host) != '127.0.0.1' or type(port) is not int or not 0 <= port <= 65535:
            raise ValueError('receiver must use an IPv4 loopback address')
        if type(concurrency) is not int or not 1 <= concurrency <= 64:
            raise ValueError('invalid receiver concurrency')
        if type(connection_deadline) not in (int, float) or not 0 < connection_deadline <= 60:
            raise ValueError('invalid receiver deadline')
        if not isinstance(bots, (set, frozenset)) or not bots or not bots <= enrolled_bots():
            raise ValueError('invalid receiver bot roster')
        self.config_root, self.inbox_root, self.owner = config_root, inbox_root, owner
        self.bots = frozenset(bots)
        self.on_accepted = on_accepted
        self.connection_deadline = connection_deadline
        self.slots = BoundedSemaphore(concurrency)
        super().__init__((host, port), Handler)

    def add_bots(self, bots):
        combined = self.bots | frozenset(bots)
        if not combined <= enrolled_bots():
            raise ValueError('invalid receiver bot addition')
        self.bots = combined

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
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


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def setup(self):
        super().setup()
        self.connection.settimeout(5)
        self.deadline = Timer(self.server.connection_deadline, self.abort)
        self.deadline.daemon = True
        self.deadline.start()

    def abort(self):
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def finish(self):
        self.deadline.cancel()
        super().finish()

    def log_message(self, _format, *args):
        pass

    def reply(self, status):
        self.send_response_only(status)
        self.send_header('Content-Length', '0')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True

    def handle_expect_100(self):
        self.reply(417)
        return False

    def do_GET(self):
        match = HEALTH.fullmatch(self.path)
        if not match or match.group(1) not in self.server.bots:
            return self.reply(404)
        secrets = self.headers.get_all('X-Telegram-Bot-Api-Secret-Token', [])
        if len(secrets) != 1:
            return self.reply(403)
        bot = match.group(1)
        status = authorize(bot, secrets[0], config_root=self.server.config_root, owner=self.server.owner)
        if status != 200:
            return self.reply(status)
        try:
            with intake_lock(bot, self.server.inbox_root, exclusive=False, owner=self.server.owner):
                if paused(bot, self.server.inbox_root, owner=self.server.owner):
                    status = 503
                else:
                    store = UpdateStore(bot, self.server.inbox_root, owner=self.server.owner)
                    try:
                        store.stats()
                    finally:
                        store.close()
                    status = 204
        except (OSError, ValueError, InboxError, IdentityError, sqlite3.Error):
            status = 503
        return self.reply(status)

    def do_POST(self):
        match = PATH.fullmatch(self.path)
        lengths = self.headers.get_all('Content-Length', [])
        secrets = self.headers.get_all('X-Telegram-Bot-Api-Secret-Token', [])
        if not match or match.group(1) not in self.server.bots:
            return self.reply(404)
        if (len(lengths) != 1 or not re.fullmatch(r'[0-9]{1,10}', lengths[0], re.ASCII)
                or self.headers.get_all('Transfer-Encoding', [])):
            return self.reply(400)
        length = int(lengths[0])
        if length > MAX_PAYLOAD:
            return self.reply(413)
        if len(secrets) != 1:
            return self.reply(403)
        status = authorize(match.group(1), secrets[0], config_root=self.server.config_root,
                           owner=self.server.owner)
        if status != 200:
            return self.reply(status)
        body = read_body(self, length)
        if body is None:
            return self.reply(408)
        try:
            with intake_lock(match.group(1), self.server.inbox_root, exclusive=False, owner=self.server.owner):
                if paused(match.group(1), self.server.inbox_root, owner=self.server.owner):
                    status = 503
                else:
                    status = accept(match.group(1), secrets[0], body, config_root=self.server.config_root,
                                    inbox_root=self.server.inbox_root, owner=self.server.owner)
        except (OSError, ValueError, InboxError):
            return self.reply(503)
        if status == 200 and self.server.on_accepted is not None:
            try:
                self.server.on_accepted(match.group(1))
            except Exception:
                pass  # The committed update remains available for the periodic scan.
        return self.reply(status)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--config-root', required=True)
    parser.add_argument('--inbox-root', required=True)
    args = parser.parse_args()
    with Server(('127.0.0.1', args.port), args.config_root, args.inbox_root) as server:
        server.serve_forever()


if __name__ == '__main__':
    main()
