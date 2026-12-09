#!/usr/bin/env python3
"""Exercise scoped legacy session translation and proxy authorization."""
import hashlib
import hmac
import http.client
import http.server
import json
import os
from pathlib import Path
import tempfile
from threading import Thread
import time

from t4panel_session_bridge import Server
from t4panel_session_bridge_auth import load, translate

BOT, PEER = "8863203143", "8973044179"
SOURCE, TARGET = "a" * 64, "b" * 64


def signed(kind, bot, zone, expiration, deadline, key):
    claims = f"{kind}:{bot}:{zone}:{expiration}:{deadline}"
    return claims + "." + hmac.new(bytes.fromhex(key), claims.encode(), hashlib.sha256).hexdigest()


def rejects(action):
    try:
        action()
    except (OSError, ValueError):
        return
    raise AssertionError("unsafe session was accepted")


class Agent(http.server.BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass

    def request(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.requests.append((self.path, self.headers.get("Authorization"), body))
        payload = b'{"ok":true}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = request
    do_POST = request


def request(port, path, token, *, method="GET", body=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path, body=body, headers={"Authorization": "Bearer " + token})
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def check_auth(mappings, now):
    token = signed("zone", BOT, "pizza", now + 300, now + 600, SOURCE)
    bot, converted = translate(token, mappings, now=now)
    assert bot == BOT and converted == signed("zone", BOT, "pizza-next", now + 300, now + 600, TARGET)
    assert translate(converted, mappings, now=now)[1] == converted
    rejects(lambda: translate(token + "a", mappings, now=now))
    rejects(lambda: translate(signed("zone", PEER, "pizza", now + 300, now + 600, SOURCE), mappings, now=now))
    rejects(lambda: translate(signed("zone", BOT, "pizza", now - 1, now + 600, SOURCE), mappings, now=now))
    rejects(lambda: translate(signed("zone", BOT, "pizza", now + 3601, now + 3601, SOURCE), mappings, now=now))
    rejects(lambda: translate(signed("zone", BOT, "pizza", now + 300, now + 901, SOURCE), mappings, now=now))
    rejects(lambda: translate(signed("exchange", BOT, "pizza", now + 31, now + 600, SOURCE), mappings, now=now))
    rejects(lambda: translate(signed("zone2", BOT, "pizza", now + 300, now + 600, SOURCE), mappings, now=now))
    rejects(lambda: translate(token, mappings, now=now + 901))
    return token, converted


def check_proxy(mappings, token, converted):
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Agent) as agent:
        agent.requests = []
        agent_thread = Thread(target=agent.serve_forever, daemon=True)
        agent_thread.start()
        with Server(("127.0.0.1", 0), agent.server_port, mappings) as bridge:
            thread = Thread(target=bridge.serve_forever, daemon=True)
            thread.start()
            try:
                assert request(bridge.server_port, "/v1/files/" + BOT, token)[0] == 200
                assert agent.requests[-1][1] == "Bearer " + converted
                assert request(bridge.server_port, "/v1/session/refresh", token, method="POST")[0] == 200
                assert request(bridge.server_port, "/v1/files/" + PEER, token)[0] == 404
                assert request(bridge.server_port, "/v1/capabilities", token)[0] == 404
                assert request(bridge.server_port, "/v1/files/" + BOT, token + "bad")[0] == 401
                assert len(agent.requests) == 2
            finally:
                bridge.shutdown()
                thread.join()
        agent.shutdown()
        agent_thread.join()


def run():
    now = int(time.time())
    row = {"botId": BOT, "sourceZone": "pizza", "sourceKey": SOURCE, "targetZone": "pizza-next",
           "targetKey": TARGET, "expiresAt": now + 900}
    with tempfile.TemporaryDirectory() as name:
        path = Path(name) / "mappings"
        path.write_text(json.dumps({"schema": 1, "bots": [row]}))
        path.chmod(0o600)
        mappings = load(path)
        token, converted = check_auth(mappings, now)
        check_proxy(mappings, token, converted)
        path.chmod(0o644)
        rejects(lambda: load(path))
        path.chmod(0o600)
        path.write_text(json.dumps({"schema": 1, "bots": [row, row]}))
        rejects(lambda: load(path))
        path.unlink()
        path.symlink_to("missing")
        rejects(lambda: load(path))
    print("Scoped legacy session translation and proxy checks passed")


if __name__ == "__main__":
    run()
