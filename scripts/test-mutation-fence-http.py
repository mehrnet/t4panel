#!/usr/bin/env python3
"""Exercise the packaged agent's opt-in write fence through its HTTP API."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from t4panel_source_fence import prepare
from t4panel_access_gate import set_denied
from t4panel_access_epoch import set_epoch

SOURCE = Path(__file__).with_name("test-agent-worktrees.py")
SPEC = importlib.util.spec_from_file_location("worktrees", SOURCE)
worktrees = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(worktrees)
POLICY_SPEC = importlib.util.spec_from_file_location('policy', Path(__file__).with_name('test-router-policy-api.py'))
policy = importlib.util.module_from_spec(POLICY_SPEC)
POLICY_SPEC.loader.exec_module(policy)
LIFECYCLE_SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
lifecycle = importlib.util.module_from_spec(LIFECYCLE_SPEC)
LIFECYCLE_SPEC.loader.exec_module(lifecycle)
BOTS = ("8863203143", "8973044179")


def start_database(root, socket_path=None):
    data = root / "mariadb"
    sock = root / "mysql.sock" if socket_path is None else Path(socket_path)
    subprocess.run(["mariadb-install-db", "--no-defaults", "--user=root", f"--datadir={data}",
                    "--auth-root-authentication-method=normal", "--skip-test-db"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    server = subprocess.Popen(["mariadbd", "--no-defaults", "--user=root", f"--datadir={data}",
                               f"--socket={sock}", f"--pid-file={root}/mysql.pid", "--skip-networking",
                               f"--log-error={root}/mysql.log"])
    client = ["mariadb", "--no-defaults", f"--socket={sock}", "-uroot"]
    for _ in range(150):
        if server.poll() is not None:
            raise RuntimeError("disposable MariaDB exited during startup")
        if sock.exists() and subprocess.run(client + ["-e", "SELECT 1"],
                                            stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL).returncode == 0:
            break
        time.sleep(.1)
    else:
        server.terminate()
        server.wait(timeout=15)
        raise RuntimeError("disposable MariaDB did not start")
    sql = ("CREATE DATABASE fence_test; CREATE USER 'fence'@'localhost' IDENTIFIED BY 'fixture'; "
           "GRANT ALL ON `fence\\_test`.* TO 'fence'@'localhost'; "
           "CREATE TABLE fence_test.items (id INT PRIMARY KEY, value VARCHAR(32)); "
           "INSERT INTO fence_test.items VALUES (1,'initial'); "
           "CREATE DATABASE peer_test; CREATE USER 'peer'@'localhost' IDENTIFIED BY 'fixture'; "
           "GRANT ALL ON `peer\\_test`.* TO 'peer'@'localhost'; "
           "CREATE TABLE peer_test.items (id INT PRIMARY KEY, value VARCHAR(32)); "
           "INSERT INTO peer_test.items VALUES (1,'peer')")
    subprocess.run(client + ["-e", sql], check=True)
    return server, sock, client


def exercise_database(base, grants, locks, client):
    bot = BOTS[0]
    root = f"/v1/database/{bot}"
    for source, target in ((BOTS[0], "peer_test"), (BOTS[1], "fence_test")):
        code, body = worktrees.call(base, "POST", f"/v1/database/{source}/query", grants[source],
                                    {"sql": f"SELECT * FROM {target}.items"})
        worktrees.expect(code, 422, body)
    requests = [
        ("PUT", root, {"table": "items", "column": "value", "key": "1",
                       "expected": "initial", "value": "edited"}),
        ("POST", root + "/rows", {"action": "insert", "table": "items",
                                  "values": {"id": "2", "value": "two"}}),
        ("POST", root + "/rows/batch-delete", {"table": "items",
                                               "rows": [{"id": "1", "value": "initial"}]}),
        ("POST", root + "/query", {"sql": "UPDATE items SET value = 'blocked'", "confirm_write": True}),
        ("POST", root + "/table-import", {"table": "items", "sql": "invalid", "apply": True}),
    ]
    with (locks / f"{bot}.lock").open("r") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for method, path, payload in requests:
            code, body = worktrees.call(base, method, path, grants[bot], payload)
            worktrees.expect(code, 503, body)
        code, body = worktrees.call(base, "POST", root + "/query", grants[bot],
                                    {"sql": "SELECT * FROM items"})
        worktrees.expect(code, 200, body)
        assert json.loads(body)["rows"] == [["1", "initial"]]
    code, body = worktrees.call(base, *requests[0][:2], grants[bot], requests[0][2])
    worktrees.expect(code, 200, body)
    code, body = worktrees.call(base, "POST", root + "/query", grants[bot],
                                {"sql": "SELECT * FROM items"})
    worktrees.expect(code, 200, body)
    assert json.loads(body)["rows"] == [["1", "edited"]]
    subprocess.run(client + ["-e", "CREATE TRIGGER fence_test.slow_update BEFORE UPDATE ON "
                             "fence_test.items FOR EACH ROW SET @slow = SLEEP(5)"], check=True)
    slow = {"table": "items", "column": "value", "key": "1",
            "expected": "edited", "value": "slow"}
    code, body = worktrees.call(base, "PUT", root, grants[bot], slow)
    worktrees.expect(code, 503, body)
    with (locks / f"{bot}.lock").open("r") as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            raise AssertionError("timed-out write released its lock while still executing")
        for _ in range(100):
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(.1)
        else:
            raise AssertionError("completed write did not release its lock")
    code, body = worktrees.call(base, "POST", root + "/query", grants[bot],
                                {"sql": "SELECT * FROM items"})
    worktrees.expect(code, 200, body)
    assert json.loads(body)["rows"] == [["1", "slow"]]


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


def exercise_router(base, grants, locks):
    first, peer = BOTS
    path = lambda bot: f'/v1/router/{bot}/policy'
    revisions = {}
    for bot in BOTS:
        status, body, _ = policy.call(base, 'GET', path(bot), grants[bot])
        policy.expect(status, 200, body)
        revisions[bot] = json.loads(body)['revision']
    def save(bot):
        return policy.call(base, 'PUT', path(bot), grants[bot], {'blocked_paths': ['/private']},
                           {'If-Match': f'"{revisions[bot]}"'})
    with (locks / f'{first}.lock').open('r') as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        status, body, _ = save(first)
        policy.expect(status, 503, body)
        status, body, _ = save(peer)
        policy.expect(status, 200, body)
    status, body, _ = save(first)
    policy.expect(status, 200, body)


def exercise_source_fence(root, base, grants, locks, gate, epochs, zone, key, expiry):
    first, peer = BOTS
    life, inbox = root / 'lifecycle', root / 'inbox'
    life.mkdir(mode=0o700)
    inbox.mkdir(mode=0o700)
    manager, _routes, _runtime, _locks = lifecycle.fixture(life)
    manager.stop(first, timeout=0)
    lock = locks / f'{first}.lock'
    lock.touch(mode=0o640)
    lock.chmod(0o640)
    result = prepare(manager, first, 'pizza', 'pasta', 2, 'a' * 32, b'k' * 32,
                     gate, locks, inbox, epochs, 1)
    assert result['proof']['kind'] == 'source_runtime_stopped'
    status, body = worktrees.call(base, 'GET', f'/v1/files/{first}/same.txt', grants[first])
    worktrees.expect(status, 401, body)
    status, body = worktrees.call(base, 'PUT', f'/v1/files/{first}/same.txt', grants[first],
                                  {'expected': 'released', 'text': 'denied'})
    worktrees.expect(status, 401, body)
    status, body = worktrees.call(base, 'GET', f'/v1/files/{peer}/same.txt', grants[peer])
    worktrees.expect(status, 200, body)
    set_denied(first, gate, False)
    status, body = worktrees.call(base, 'GET', f'/v1/files/{first}/same.txt', grants[first])
    worktrees.expect(status, 401, body)
    fresh = worktrees.token(f'zone2:{first}:{zone}:2:{expiry}:{expiry}', key)
    status, body = worktrees.call(base, 'GET', f'/v1/files/{first}/same.txt', fresh)
    worktrees.expect(status, 200, body)


def main():
    if os.geteuid() != 0:
        raise SystemExit("requires root for a disposable root-owned fence")
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="t4panel-fence-http-") as temporary:
        root = Path(temporary)
        locks = root / "locks"
        policies = root / "policies"
        gate = root / "gate"
        epochs = root / "epochs"
        trees = root / "trees"
        snapshot = root / "snapshot"
        for path in (locks, trees, snapshot, policies, gate, epochs):
            path.mkdir(mode=0o700)
        worktrees.ownership.make_stage(trees)
        database, socket_path, client = start_database(root)
        for bot, value in zip(BOTS, ("alpha", "beta")):
            set_epoch(bot, epochs, None, 1)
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
                    "T4PANEL_AGENT_MUTATION_FENCE_ROOT": str(locks),
                    "T4PANEL_AGENT_ACCESS_GATE_ROOT": str(gate),
                    "T4PANEL_AGENT_ACCESS_EPOCH_ROOT": str(epochs),
                    "T4PANEL_AGENT_ROUTER_POLICY_ROOT": str(policies),
                    "T4PANEL_AGENT_DATABASE_EDIT_BOT": BOTS[0],
                    "T4PANEL_AGENT_DATABASES": json.dumps({
                        BOTS[0]: [str(socket_path), "fence_test", "fence", "fixture"],
                        BOTS[1]: [str(socket_path), "peer_test", "peer", "fixture"]})})
        logs = tempfile.TemporaryFile()
        server = subprocess.Popen([str(binary), "serve"], env=env, stdout=logs,
                                  stderr=subprocess.STDOUT, start_new_session=True)
        try:
            base = f"http://127.0.0.1:{port}"
            worktrees.wait_ready(server, base, server_token, logs)
            expiry = int(time.time()) + 1800
            grants = {bot: worktrees.token(f"zone2:{bot}:{zone}:1:{expiry}:{expiry}", key)
                      for bot in BOTS}
            exercise_database(base, grants, locks, client)
            exercise_router(base, grants, locks)
            exercise(base, grants, locks, trees)
            exercise_source_fence(root, base, grants, locks, gate, epochs, zone, key, expiry)
        except Exception:
            logs.seek(0)
            print(logs.read().decode(errors="replace"), file=sys.stderr)
            raise
        finally:
            worktrees.stop_server(server, logs)
            database.terminate()
            database.wait(timeout=15)
    print("packaged agent mutation fence HTTP isolation passed")


if __name__ == "__main__":
    main()
