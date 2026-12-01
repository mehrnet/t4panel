#!/usr/bin/env python3
"""Exercise the packaged agent's opt-in write fence through its HTTP API."""
import fcntl
import importlib.util
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

SOURCE = Path(__file__).with_name("test-agent-worktrees.py")
SPEC = importlib.util.spec_from_file_location("worktrees", SOURCE)
worktrees = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(worktrees)
BOTS = ("8863203143", "8973044179")


def exercise(base, grants, locks, trees):
    first, peer = BOTS
    path = lambda bot: f"/v1/files/{bot}/same.txt"
    def save(bot, old, new):
        return worktrees.call(base, "PUT", path(bot), grants[bot],
                              {"expected": old, "text": new})
    with (locks / f"{first}.lock").open("r") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        status, body = save(first, "alpha", "blocked")
        worktrees.expect(status, 503, body)
        status, body = worktrees.call(base, "POST", f"/v1/files/{first}", grants[first],
                                     {"action": "mkdir", "path": "blocked"})
        worktrees.expect(status, 503, body)
        status, body = worktrees.call(base, "GET", path(first), grants[first])
        worktrees.expect(status, 200, body)
        status, body = save(peer, "beta", "peer")
        worktrees.expect(status, 200, body)
        assert (trees / first / "same.txt").read_text() == "alpha"
    status, body = save(first, "alpha", "released")
    worktrees.expect(status, 200, body)
    status, body = worktrees.call(base, "PUT", path(peer), grants[first],
                                 {"expected": "peer", "text": "unauthorized"})
    worktrees.expect(status, 401, body)
    lock = locks / f"{first}.lock"
    lock.chmod(0o666)
    status, body = save(first, "released", "unsafe")
    worktrees.expect(status, 503, body)
    lock.unlink()
    status, body = save(first, "released", "missing")
    worktrees.expect(status, 503, body)
    assert (trees / first / "same.txt").read_text() == "released"


def main():
    if os.geteuid() != 0:
        raise SystemExit("requires root for a disposable root-owned fence")
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="t4panel-fence-http-") as temporary:
        root = Path(temporary)
        locks = root / "locks"
        trees = root / "trees"
        snapshot = root / "snapshot"
        for path in (locks, trees, snapshot):
            path.mkdir(mode=0o700)
        for bot, value in zip(BOTS, ("alpha", "beta")):
            (trees / bot).mkdir()
            (trees / bot / "same.txt").write_text(value)
            lock = locks / f"{bot}.lock"
            lock.touch(mode=0o640)
            lock.chmod(0o640)
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            port = reserve.getsockname()[1]
        key = bytes(range(32))
        server_token = "ab" * 32
        zone = "ci-fixture"
        env = {k: v for k, v in os.environ.items() if not k.startswith("T4PANEL_AGENT_")}
        env.update({"T4PANEL_AGENT_LISTEN": f"127.0.0.1:{port}",
                    "T4PANEL_AGENT_TOKEN": server_token, "T4PANEL_AGENT_ZONE": zone,
                    "T4PANEL_AGENT_GRANT_KEY": key.hex(),
                    "T4PANEL_AGENT_FILE_ROOT": str(snapshot),
                    "T4PANEL_AGENT_WORKTREE_PARENT": str(trees),
                    "T4PANEL_AGENT_DYNAMIC_WORKTREES": "1",
                    "T4PANEL_AGENT_MUTATION_FENCE_ROOT": str(locks)})
        logs = tempfile.TemporaryFile()
        server = subprocess.Popen([str(binary), "serve"], env=env, stdout=logs,
                                  stderr=subprocess.STDOUT, start_new_session=True)
        try:
            base = f"http://127.0.0.1:{port}"
            worktrees.wait_ready(server, base, server_token, logs)
            expiry = int(time.time()) + 1800
            grants = {bot: worktrees.token(f"zone:{bot}:{zone}:{expiry}:{expiry}", key)
                      for bot in BOTS}
            exercise(base, grants, locks, trees)
        except Exception:
            logs.seek(0)
            print(logs.read().decode(errors="replace"), file=sys.stderr)
            raise
        finally:
            worktrees.stop_server(server, logs)
    print("packaged agent mutation fence HTTP isolation passed")


if __name__ == "__main__":
    main()
