#!/usr/bin/env python3
"""Test durable, bot-scoped router policy revisions through the packaged agent."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


BOT_A = "8863203143"
BOT_B = "8973044179"
ZONE = "policy-test-zone"
KEY = bytes(range(32))
SERVER_TOKEN = "ab" * 32


def session(bot):
    now = int(time.time())
    claims = f"zone:{bot}:{ZONE}:{now + 1800}:{now + 3600}"
    signature = hmac.new(KEY, claims.encode(), hashlib.sha256).hexdigest()
    return f"{claims}.{signature}"


def call(base, method, path, token=None, body=None, headers=None):
    values = dict(headers or {})
    if token:
        values["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        values["Content-Type"] = "application/json"
    request = Request(base + path, data=data, headers=values, method=method)
    try:
        with urlopen(request, timeout=3) as response:
            return response.status, response.read(), response.headers
    except HTTPError as error:
        return error.code, error.read(), error.headers


def expect(status, wanted, body):
    assert status == wanted, f"expected HTTP {wanted}, got {status}: {body[:300]!r}"


def run_server(binary, snapshot, policy_root, applied_file, port, logs):
    env = {name: value for name, value in os.environ.items()
           if not name.startswith("T4PANEL_AGENT_")}
    env.update({
        "T4PANEL_AGENT_LISTEN": f"127.0.0.1:{port}",
        "T4PANEL_AGENT_TOKEN": SERVER_TOKEN,
        "T4PANEL_AGENT_ZONE": ZONE,
        "T4PANEL_AGENT_GRANT_KEY": KEY.hex(),
        "T4PANEL_AGENT_FILE_ROOT": str(snapshot),
        "T4PANEL_AGENT_ROUTER_POLICY_ROOT": str(policy_root),
        "T4PANEL_AGENT_ROUTER_APPLIED_FILE": str(applied_file),
    })
    process = subprocess.Popen([str(binary), "serve"], env=env, stdout=logs,
                               stderr=subprocess.STDOUT, start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        if process.poll() is not None:
            break
        try:
            status, _, _ = call(base, "GET", "/v1/capabilities", SERVER_TOKEN)
            if status == 200:
                return process, base
        except URLError:
            pass
        time.sleep(0.05)
    stop(process)
    logs.seek(0)
    raise AssertionError(f"agent did not start: {logs.read().decode(errors='replace')}")


def stop(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)


def exercise(base, applied_file):
    path = f"/v1/router/{BOT_A}/policy"
    token_a, token_b = session(BOT_A), session(BOT_B)
    status, body, response_headers = call(base, "GET", path, token_a)
    expect(status, 200, body)
    initial = json.loads(body)
    assert initial["blocked_paths"] == [] and initial["applied"] is False
    assert response_headers["ETag"] == f'"{initial["revision"]}"'
    applied_file.write_text(json.dumps({
        "schema": 1, "revision": "a" * 64, "routing_revision": "c" * 64,
        "policies": {BOT_A: initial["revision"]},
    }))
    applied_file.chmod(0o644)
    subprocess.run(["sudo", "chown", "root:root", str(applied_file)], check=True)
    status, body, _ = call(base, "GET", path, token_a)
    expect(status, 200, body)
    assert json.loads(body)["applied"] is True

    status, body, _ = call(base, "PUT", path, token_a, {"blocked_paths": ["/admin"]})
    expect(status, 428, body)
    status, body, _ = call(base, "PUT", path, token_a, {"blocked_paths": ["/admin"]},
                           {"If-Match": f'"{initial["revision"]}"'})
    expect(status, 200, body)
    saved = json.loads(body)
    assert (saved["blocked_paths"] == ["/admin"] and saved["revision"] != initial["revision"]
            and saved["applied"] is False)

    status, body, _ = call(base, "PUT", path, token_a, {"blocked_paths": ["/stale"]},
                           {"If-Match": f'"{initial["revision"]}"'})
    expect(status, 409, body)
    status, body, _ = call(base, "PUT", path, token_a, {"blocked_paths": ["/bad%2fpath"]},
                           {"If-Match": f'"{saved["revision"]}"'})
    expect(status, 400, body)
    status, body, _ = call(base, "PUT", path, token_a,
                           {"blocked_paths": ["/" + "x" * 70_000]},
                           {"If-Match": f'"{saved["revision"]}"'})
    expect(status, 413, body)
    status, body, _ = call(base, "GET", path, token_b)
    expect(status, 401, body)
    status, body, _ = call(base, "GET", f"/v1/router/{BOT_B}/policy", token_a)
    expect(status, 401, body)
    status, body, _ = call(base, "GET", f"/v1/router/{BOT_B}/policy", token_b)
    expect(status, 200, body)
    assert json.loads(body)["blocked_paths"] == []
    status, body, _ = call(base, "GET", path)
    expect(status, 401, body)
    status, body, _ = call(base, "PUT", path, body={"blocked_paths": ["/unauthorized"]},
                           headers={"If-Match": f'"{saved["revision"]}"'})
    expect(status, 401, body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(call, base, "PUT", path, token_a,
                             {"blocked_paths": [f"/parallel-{index}"]},
                             {"If-Match": f'"{saved["revision"]}"'}) for index in range(2)]
        statuses = sorted(task.result()[0] for task in tasks)
    assert statuses == [200, 409], f"concurrent writes were not serialized: {statuses}"


def main():
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="t4panel-router-policy-") as raw:
        root = Path(raw)
        snapshot, policies = root / "snapshot", root / "policies"
        applied_file = root / "applied.json"
        snapshot.mkdir(mode=0o700)
        policies.mkdir(mode=0o700)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        logs = tempfile.TemporaryFile()
        process, base = run_server(binary, snapshot, policies, applied_file, port, logs)
        try:
            exercise(base, applied_file)
        finally:
            stop(process)
        process, base = run_server(binary, snapshot, policies, applied_file, port, logs)
        try:
            status, body, _ = call(base, "GET", f"/v1/router/{BOT_A}/policy", session(BOT_A))
            expect(status, 200, body)
            assert json.loads(body)["blocked_paths"] in (["/parallel-0"], ["/parallel-1"])
        finally:
            stop(process)
            logs.close()
    print("router policy authentication, revision conflicts and persistence passed")


if __name__ == "__main__":
    main()
