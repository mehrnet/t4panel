#!/usr/bin/env python3
"""Exercise live registry changes using disposable MariaDB and an unprivileged agent."""
import fcntl
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import importlib.util
from t4panel_database_registry_writer import update as update_binding
import t4panel_mutation_fence_seal as fence_seal
from test_dynamic_database_adoption import exercise_adoption

SPEC = importlib.util.spec_from_file_location("tracked", Path(__file__).with_name("test-tracked-write-http.py"))
tracked = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tracked)
PROVISION = importlib.util.spec_from_file_location("provision", Path(__file__).with_name("provision-database-registry.py"))
provision = importlib.util.module_from_spec(PROVISION)
PROVISION.loader.exec_module(provision)
fixture, web = tracked.fixture, tracked.worktrees
FIRST, PEER = tracked.FIRST, tracked.PEER

def binding(bot, socket_path, writable=True):
    db, user = ("fence_test", "fence") if bot == FIRST else ("peer_test", "peer")
    return {"botId": bot, "socket": str(socket_path), "database": db,
            "username": user, "password": "fixture", "writable": writable}

def replace(path, contents, mode=0o640):
    temporary = path.with_name("new-registry.json")
    temporary.write_text(contents)
    os.chown(temporary, 0, tracked.AGENT.pw_gid)
    temporary.chmod(mode)
    temporary.replace(path)

def start(binary, registry, locks, extra=None):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    env = {key: value for key, value in os.environ.items() if not key.startswith("T4PANEL_AGENT_")}
    env.update({"T4PANEL_AGENT_LISTEN": f"127.0.0.1:{port}",
                "T4PANEL_AGENT_TOKEN": tracked.TOKEN, "T4PANEL_AGENT_ZONE": tracked.ZONE,
                "T4PANEL_AGENT_GRANT_KEY": tracked.KEY.hex(),
                "T4PANEL_AGENT_DATABASE_REGISTRY": str(registry),
                "T4PANEL_AGENT_MUTATION_FENCE_ROOT": str(locks),
                "T4PANEL_AGENT_MUTATION_FENCE_SEALS": "1"})
    if extra:
        for key, value in extra.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
    log = tempfile.TemporaryFile()
    process = subprocess.Popen([str(binary), "serve"], env=env, stdout=log,
                               stderr=subprocess.STDOUT, preexec_fn=tracked.drop_privileges)
    return process, log, f"http://127.0.0.1:{port}"


def request(base, bot, grant, method="GET", suffix="", body=None, expected=200):
    code, raw = web.call(base, method, f"/v1/database/{bot}{suffix}", grant, body)
    web.expect(code, expected, raw)
    return raw


def save(base, bot, grant, old, new, expected=200):
    request(base, bot, grant, "PUT", body={"table": "items", "column": "value", "key": "1",
                                           "expected": old, "value": new}, expected=expected)


def update_locked(path, locks, bots, contents):
    held = []
    try:
        for bot in sorted(bots):
            handle = (locks / f"{bot}.lock").open("r")
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held.append(handle)
        replace(path, contents)
    finally:
        for handle in reversed(held):
            handle.close()


def document(rows):
    return json.dumps({"schema": 1, "bindings": rows})


def replaced_fence(base, path, locks, first, peer, one):
    lock, old = locks / f"{FIRST}.lock", locks / f"{FIRST}.old"
    lock.rename(old)
    lock.touch(mode=0o640)
    os.chown(lock, 0, tracked.AGENT.pw_gid)
    try:
        save(base, FIRST, first, "first", "forbidden", expected=503)
        try:
            update_binding(FIRST, one, {**one, "writable": False}, path=path, fences=locks)
        except ValueError:
            pass
        else:
            raise AssertionError("registry writer accepted a replaced bot lock")
        save(base, PEER, peer, "second", "peer-safe")
        save(base, PEER, peer, "peer-safe", "second")
    finally:
        lock.unlink()
        old.rename(lock)


def exercise_revocation(base, path, locks, client, first, peer, one, two):
    two["writable"] = True
    update_binding(PEER, {**two, "writable": False}, two, path=path, fences=locks)
    subprocess.run(client + ["-e", "CREATE TRIGGER fence_test.slow_update BEFORE UPDATE ON "
                             "fence_test.items FOR EACH ROW SET @slow = SLEEP(4)"], check=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        write = pool.submit(save, base, FIRST, first, "still-working", "slow", 503)
        with (locks / f"{FIRST}.lock").open("r") as held:
            for _ in range(50):
                try:
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(held, fcntl.LOCK_UN)
                except BlockingIOError:
                    break
                time.sleep(.05)
            else:
                raise AssertionError("the in-flight write did not hold its fence")
            try:
                update_binding(FIRST, one, {**one, "writable": False}, path=path, fences=locks)
            except BlockingIOError:
                pass
            else:
                raise AssertionError("revocation overlapped an in-flight write")
            save(base, PEER, peer, "second", "peer-unaffected")
            write.result(timeout=5)
            for _ in range(100):
                try:
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(.1)
            else:
                raise AssertionError("completed write did not release its fence")
            fcntl.flock(held, fcntl.LOCK_UN)
    update_binding(FIRST, one, {**one, "writable": False}, path=path, fences=locks)
    save(base, FIRST, first, "slow", "revoked", expected=403)
    save(base, PEER, peer, "peer-unaffected", "peer-continues")


def exercise(base, path, locks, socket_path, client):
    first, peer = tracked.grant(FIRST), tracked.grant(PEER)
    one, two = binding(FIRST, socket_path), binding(PEER, socket_path)
    request(base, FIRST, first)
    request(base, PEER, peer, expected=404)
    request(base, FIRST, peer, expected=401)
    save(base, FIRST, first, "initial", "first")
    exercise_adoption(base, path, locks, first, two, save)
    update_binding(PEER, None, two, path=path, fences=locks)
    request(base, PEER, peer)
    save(base, PEER, peer, "peer", "second")
    replaced_fence(base, path, locks, first, peer, one)
    request(base, PEER, first, expected=401)
    code, raw = web.call(base, "POST", f"/v1/database/{FIRST}/query", first,
                         {"sql": "SELECT * FROM peer_test.items"})
    web.expect(code, 422, raw)
    update_binding(PEER, two, {**two, "writable": False}, path=path, fences=locks)
    two["writable"] = False
    request(base, PEER, peer)
    save(base, PEER, peer, "second", "forbidden", expected=403)
    save(base, FIRST, first, "first", "still-working")
    update_binding(PEER, two, None, path=path, fences=locks)
    request(base, PEER, peer, expected=404)
    for contents in ("invalid", document([one, {**two, "database": "fence_test"}])):
        update_locked(path, locks, [FIRST, PEER], contents)
        request(base, FIRST, first, expected=503)
    update_locked(path, locks, [FIRST, PEER], document([one, two]))
    request(base, FIRST, first)
    replace(path, document([one, two]), 0o644)
    request(base, FIRST, first, expected=503)
    update_locked(path, locks, [FIRST], document([one, two]))
    os.link(path, path.with_name("hardlink"))
    request(base, FIRST, first, expected=503)
    path.with_name("hardlink").unlink()
    path.unlink()
    path.symlink_to("missing")
    request(base, FIRST, first, expected=503)
    update_locked(path, locks, [FIRST], document([one, two]))
    request(base, FIRST, first)
    values = subprocess.check_output(client + ["-N", "-e", "SELECT value FROM fence_test.items; "
                                                "SELECT value FROM peer_test.items"], text=True)
    assert values.splitlines() == ["still-working", "second"]
    exercise_revocation(base, path, locks, client, first, peer, one, two)


def main():
    if os.geteuid() != 0 or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("requires an isolated root GitHub Actions runner")
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="t4panel-dynamic-database-") as temporary:
        root = Path(temporary)
        root.chmod(0o755)
        copied = root / "agent"
        shutil.copyfile(binary, copied)
        copied.chmod(0o755)
        locks, config = root / "locks", root / "config"
        locks.mkdir(mode=0o750)
        os.chown(locks, 0, tracked.AGENT.pw_gid)
        provision.provision(config, tracked.AGENT.pw_gid)
        for bot in (FIRST, PEER):
            lock = locks / f"{bot}.lock"
            lock.touch(mode=0o640)
            os.chown(lock, 0, tracked.AGENT.pw_gid)
            if bot == FIRST:
                directory = os.open(locks, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    fence_seal.create(directory, bot, lock.stat(), tracked.AGENT.pw_gid)
                finally:
                    os.close(directory)
        database, socket_path, client = fixture.start_database(root)
        path = config / "databases.json"
        process = log = None
        try:
            update_binding(FIRST, None, binding(FIRST, socket_path), path=path, fences=locks)
            for extra in ({"T4PANEL_AGENT_DATABASES": "{}"},
                          {"T4PANEL_AGENT_DATABASE_EDIT_BOT": FIRST},
                          {"T4PANEL_AGENT_MUTATION_FENCE_ROOT": None},
                          {"T4PANEL_AGENT_MUTATION_FENCE_SEALS": None}):
                failed, failed_log, _ = start(copied, path, locks, extra)
                assert failed.wait(timeout=5) != 0
                failed_log.close()
            process, log, base = start(copied, path, locks)
            web.wait_ready(process, base, tracked.TOKEN, log)
            pid = process.pid
            exercise(base, path, locks, socket_path, client)
            assert process.poll() is None and process.pid == pid
        finally:
            if process and process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            if log:
                log.close()
            database.terminate()
            database.wait(timeout=15)
    print("dynamic database registry: live changes, protected files and tenant isolation passed")


if __name__ == "__main__":
    main()
