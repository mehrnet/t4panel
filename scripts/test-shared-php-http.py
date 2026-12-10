#!/usr/bin/env python3
"""Exercise the shared PHP control contract through the built zone agent."""
import hashlib
import hmac
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time

BOT, PEER = "8863203143", "8973044179"
KEY = b"p" * 32
DIRECTORY = Path("/run/t4panel-lifecycle")
SOCKET = DIRECTORY / "php-control.sock"


def grant(bot):
    now = int(time.time())
    claims = f"zone:{bot}:pizza:{now + 1800}:{now + 3600}"
    return claims + "." + hmac.new(KEY, claims.encode(), hashlib.sha256).hexdigest()


def call(port, method, bot, token, body=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        payload = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        connection.request(method, f"/v1/php/{bot}", payload, headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def serve(listener, stop, calls):
    listener.settimeout(.2)
    while not stop.is_set():
        try:
            connection, _ = listener.accept()
        except TimeoutError:
            continue
        with connection:
            raw = connection.makefile("rb").read(257)
            request = json.loads(raw)
            calls.append(request)
            version = request.get("version", "8.5")
            response = {"ok": True, "data": {"botId": request["botId"], "phpVersion": version}}
            connection.sendall(json.dumps(response).encode() + b"\n")


def exercise(port, calls):
    code, body = call(port, "GET", BOT, grant(BOT))
    assert code == 200 and json.loads(body)["current"] == "8.5"
    code, body = call(port, "PUT", BOT, grant(BOT), {"version": "8.4"})
    assert code == 200 and json.loads(body)["version"] == "8.4"
    assert calls == [{"action": "status", "botId": BOT},
                     {"action": "change", "botId": BOT, "version": "8.4"}]
    assert call(port, "GET", PEER, grant(BOT))[0] == 401
    assert call(port, "PUT", BOT, grant(BOT), {"version": "9.0"})[0] == 400
    assert len(calls) == 2


def main(binary):
    if os.geteuid() != 0 or SOCKET.exists():
        raise RuntimeError("fixture requires root and an unused control socket")
    created_directory = not DIRECTORY.exists()
    DIRECTORY.mkdir(mode=0o755, parents=True, exist_ok=True)
    try:
        run_fixture(binary)
    finally:
        if created_directory:
            DIRECTORY.rmdir()
    print("shared PHP HTTP authorization and socket contract passed")


def run_fixture(binary):
    stop, calls = Event(), []
    with tempfile.TemporaryDirectory(prefix="t4panel-php-http-") as root, socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(SOCKET))
        listener.listen(4)
        thread = Thread(target=serve, args=(listener, stop, calls), daemon=True)
        thread.start()
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        env = {key: value for key, value in os.environ.items() if not key.startswith("T4PANEL_AGENT_")}
        env.update({"T4PANEL_AGENT_LISTEN": f"127.0.0.1:{port}", "T4PANEL_AGENT_TOKEN": "a" * 64,
                    "T4PANEL_AGENT_ZONE": "pizza", "T4PANEL_AGENT_GRANT_KEY": KEY.hex(),
                    "T4PANEL_AGENT_FILE_ROOT": root, "T4PANEL_AGENT_SHARED_PHP": "1"})
        process = subprocess.Popen([binary, "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.1):
                        break
                except OSError:
                    if process.poll() is not None:
                        raise RuntimeError("agent exited before startup")
                    time.sleep(.05)
            else:
                raise RuntimeError("agent did not start")
            exercise(port, calls)
        finally:
            process.terminate()
            process.wait(timeout=10)
            stop.set()
            thread.join(timeout=5)
            SOCKET.unlink(missing_ok=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: test-shared-php-http.py AGENT_BINARY")
    main(sys.argv[1])
