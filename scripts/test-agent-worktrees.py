#!/usr/bin/env python3
"""Exercise per-bot worktree routing through the packaged agent HTTP API."""
import base64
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
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import test_worktree_owner_guard as ownership

def token(claims, key):
    signature = hmac.new(key, claims.encode(), hashlib.sha256).hexdigest()
    return f"{claims}.{signature}"


def call(base, method, path, bearer=None, body=None):
    headers = {}
    data = None
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = Request(base + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=3) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def expect(status, expected, body=b""):
    assert status == expected, f"expected HTTP {expected}, got {status}: {body[:300]!r}"


def action(base, bot, grant, payload):
    status, body = call(base, "POST", f"/v1/files/{bot}", grant, payload)
    expect(status, 200, body)


def exercise_reads(base, bots, grants, read_grants):
    status, raw = call(base, "GET", f"/v1/files/{bots[0]}", read_grants[bots[0]])
    expect(status, 200, raw)
    assert json.loads(raw)["writable"] is False
    assert any(item["path"] == "same.txt" for item in json.loads(raw)["entries"])
    status, raw = call(base, "GET", f"/v1/files/{bots[1]}/same.txt", grants[bots[1]])
    expect(status, 200, raw)
    assert json.loads(raw)["text"] == "beta"
    status, raw = call(base, "GET", f"/v1/files/{bots[0]}/same.txt", read_grants[bots[0]])
    expect(status, 200, raw)
    assert json.loads(raw)["editable"] is False
    status, raw = call(base, "GET", f"/v1/files/{bots[2]}/same.txt", grants[bots[2]])
    expect(status, 200, raw)
    assert json.loads(raw)["text"] == "gamma"
    status, raw = call(base, "GET", f"/v1/files/{bots[2]}", read_grants[bots[2]])
    expect(status, 200, raw)
    status, raw = call(base, "GET", f"/v1/files/{bots[1]}", grants[bots[0]])
    expect(status, 401, raw)
    status, raw = call(base, "PUT", f"/v1/files/{bots[0]}/same.txt", read_grants[bots[0]],
                       {"expected": "alpha", "text": "read-only-write"})
    expect(status, 401, raw)


def exercise_edits(base, bot, grant):
    path = f"/v1/files/{bot}/same.txt"
    status, raw = call(base, "PUT", path, grant, {"expected": "alpha", "text": "edited"})
    expect(status, 200, raw)
    status, raw = call(base, "GET", path, grant)
    expect(status, 200, raw)
    assert json.loads(raw)["text"] == "edited"
    status, raw = call(base, "PUT", path, grant, {"expected": "alpha", "text": "stale"})
    expect(status, 409, raw)


def exercise_actions(base, bot, grant, tree):
    action(base, bot, grant, {"action": "mkdir", "path": "folder"})
    action(base, bot, grant, {"action": "upload", "path": "folder/blob.bin",
                              "data": base64.b64encode(b"fixture-bytes").decode()})
    action(base, bot, grant, {"action": "copy", "path": "folder/blob.bin",
                              "destination": "copy.bin"})
    status, raw = call(base, "GET", f"/v1/download/{bot}/copy.bin", grant)
    expect(status, 200, raw)
    assert raw == b"fixture-bytes"
    action(base, bot, grant, {"action": "move", "path": "copy.bin",
                              "destination": "moved.bin"})
    action(base, bot, grant, {"action": "delete_file", "path": "moved.bin"})
    action(base, bot, grant, {"action": "delete_file", "path": "folder/blob.bin"})
    action(base, bot, grant, {"action": "delete_directory", "path": "folder"})
    assert (tree / "same.txt").read_text() == "edited"


def exercise_router_preview(base, bots, grants):
    policy = {"blocked_paths": ["/admin", "/api/private"]}
    for bot in bots:
        status, raw = call(base, "POST", f"/v1/router/{bot}/preview", grants[bot], policy)
        expect(status, 200, raw)
        result = json.loads(raw)
        assert result == {"blockedMatchers": ["/admin", "/admin/*", "/api/private", "/api/private/*"],
                          "applied": False}
    status, raw = call(base, "POST", f"/v1/router/{bots[1]}/preview", grants[bots[0]], policy)
    expect(status, 401, raw)


def test_server(binary, parent, bots, runtime_users, agent_user):
    key_bytes = bytes(range(32))
    key_hex = key_bytes.hex()
    server_token = "ab" * 32
    zone = "ci-fixture"
    snapshot = parent.parent / "snapshot"
    snapshot.mkdir()
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    env = {name: value for name, value in os.environ.items()
           if not name.startswith("T4PANEL_AGENT_")}
    env.update({
        "T4PANEL_AGENT_LISTEN": f"127.0.0.1:{port}",
        "T4PANEL_AGENT_TOKEN": server_token,
        "T4PANEL_AGENT_ZONE": zone,
        "T4PANEL_AGENT_GRANT_KEY": key_hex,
        "T4PANEL_AGENT_FILE_ROOT": str(snapshot),
        "T4PANEL_AGENT_WORKTREE_PARENT": str(parent),
        "T4PANEL_AGENT_DYNAMIC_WORKTREES": "1",
    })
    logs = tempfile.TemporaryFile()
    command = [str(binary), "serve"]
    if agent_user:
        command = ["runuser", "-u", agent_user, "--", *command]
    server = subprocess.Popen(command, env=env,
                              stdout=logs, stderr=subprocess.STDOUT,
                              start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    try:
        wait_ready(server, base, server_token, logs)
        now = int(time.time())
        expiry = now + 1800
        grants = {bot: token(f"zone:{bot}:{zone}:{expiry}:{expiry}", key_bytes) for bot in bots}
        read_expiry = now + 29
        read_grants = {
            bot: token(f"v1:{bot}:{zone}:files:{read_expiry}", key_bytes) for bot in bots
        }
        status, raw = call(base, "GET", f"/v1/files/{bots[2]}", grants[bots[2]])
        expect(status, 404, raw)
        denied_bot = "7654321100"
        denied_grant = token(f"zone:{denied_bot}:{zone}:{expiry}:{expiry}", key_bytes)
        status, raw = call(base, "GET", f"/v1/files/{denied_bot}", denied_grant)
        expect(status, 404, raw)
        late_tree = parent / bots[2]
        late_tree.mkdir()
        (late_tree / "same.txt").write_text("gamma")
        if agent_user:
            ownership.provision_worktree(parent, bots[2], runtime_users[2])
        exercise_reads(base, bots, grants, read_grants)
        exercise_edits(base, bots[0], grants[bots[0]])
        if agent_user:
            ownership.exercise(parent, bots[0], grants[bots[0]], base, call, expect)
        exercise_actions(base, bots[0], grants[bots[0]], parent / bots[0])
        exercise_router_preview(base, bots, grants)
        assert (parent / bots[1] / "same.txt").read_text() == "beta"
    except (AssertionError, URLError):
        logs.seek(0)
        detail = logs.read().decode(errors="replace")
        if detail:
            print(detail, file=sys.stderr)
        raise
    finally:
        stop_server(server, logs)


def wait_ready(server, base, token_value, logs):
    for _ in range(100):
        if server.poll() is not None:
            break
        try:
            status, _ = call(base, "GET", "/v1/capabilities", token_value)
            if status == 200:
                return
        except URLError:
            pass
        time.sleep(.05)
    logs.seek(0)
    raise AssertionError(f"agent failed to become ready: {logs.read().decode(errors='replace')}")


def stop_server(server, logs):
    if server.poll() is None:
        try:
            os.killpg(server.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            server.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(server.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            server.wait()
    logs.close()


def main():
    binary = Path(sys.argv[1]).resolve()
    bots = ("8863203143", "8973044179", "7654321098")
    agent_user = os.environ.get("T4PANEL_TEST_AGENT_USER")
    runtime_users = tuple(os.environ.get("T4PANEL_TEST_RUNTIME_USERS", "").split(","))
    if agent_user and (os.geteuid() != 0 or len(runtime_users) != len(bots)):
        raise SystemExit("restricted agent fixture requires root and one runtime user per bot")
    with tempfile.TemporaryDirectory(prefix="t4panel-agent-worktrees-") as temp:
        root = Path(temp)
        if agent_user:
            root.chmod(0o711)
        parent = root / "trees"
        parent.mkdir()
        if agent_user:
            parent.chmod(0o711)
            subprocess.run(["setfacl", "-m", f"u:{agent_user}:rx", str(parent)], check=True)
        ownership.make_stage(parent, agent_user)
        for index, (bot, contents) in enumerate(zip(bots[:2], ("alpha", "beta"))):
            tree = parent / bot
            tree.mkdir()
            (tree / "same.txt").write_text(contents)
            if agent_user:
                ownership.prepare(tree, agent_user)
                ownership.provision_worktree(parent, bot, runtime_users[index])
        if agent_user:
            denied = parent / "7654321100"
            denied.mkdir(mode=0o700)
            (denied / "secret.txt").write_text("must stay private")
            (denied / "secret.txt").chmod(0o600)
        test_server(binary, parent, bots, runtime_users, agent_user)

    print("packaged agent per-bot HTTP worktree isolation passed")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        message = f"{type(error).__name__}: {error}"
        message = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title=Agent ACL integration::{message}", file=sys.stderr)
        raise
