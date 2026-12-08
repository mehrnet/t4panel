#!/usr/bin/env python3
"""Exercise durable transactional batch deletes on disposable MariaDB."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

SPEC = importlib.util.spec_from_file_location("cell", Path(__file__).with_name("test-tracked-cell-http.py"))
cell = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cell)
tracked = cell.tracked
FIRST, PEER = tracked.FIRST, tracked.PEER


def submit(base, bot, grant, operation, batch, *, confirm=True, expected=202):
    code, body = cell.call(base, "POST", bot, "/writes/batch-delete", grant,
                           {"operationId": operation, "batch": batch, "confirmDelete": confirm})
    cell.expect(code, expected, body)
    return body


def row(key, value):
    return {"id": str(key), "value": value}


def values(client, sql):
    return subprocess.check_output(client + ["-N", "-e", sql], text=True).splitlines()


def exercise(base, client, first, peer, journal):
    subprocess.run(client + ["-e", "INSERT INTO fence_test.items VALUES (2,'two'),(3,'three'),(4,'four'); "
                            "CREATE TABLE fence_test.effects (n INT NOT NULL); INSERT INTO fence_test.effects VALUES (0); "
                            "CREATE TRIGGER fence_test.counted_delete AFTER DELETE ON fence_test.items "
                            "FOR EACH ROW UPDATE fence_test.effects SET n=n+1"], check=True)
    stale = {"table": "items", "rows": [row(2, "two"), row(3, "wrong")]}
    submit(base, FIRST, first, "a" * 32, stale, confirm=False, expected=403)
    submit(base, PEER, first, "a" * 32, stale, expected=401)
    submit(base, FIRST, first, "a" * 32, {"table": "items", "rows": []}, expected=400)
    submit(base, FIRST, first, "a" * 32, stale)
    result = cell.wait_completed(base, FIRST, "a" * 32, first)
    assert result["status"] == "indeterminate"
    assert values(client, "SELECT COUNT(*) FROM fence_test.items WHERE id IN (2,3); SELECT n FROM fence_test.effects") == ["2", "0"]
    assert json.loads(submit(base, FIRST, first, "a" * 32, stale))["status"] == "indeterminate"

    batch = {"table": "items", "rows": [row(2, "two"), row(3, "three")]}
    operation = "b" * 32
    with ThreadPoolExecutor(max_workers=8) as pool:
        calls = list(pool.map(lambda _: cell.call(base, "POST", FIRST, "/writes/batch-delete", first,
                            {"operationId": operation, "batch": batch, "confirmDelete": True}), range(8)))
    assert all(code in (202, 503) for code, _ in calls), calls
    result = cell.wait_completed(base, FIRST, operation, first)
    assert result["status"] == "completed" and result["affectedRows"] == 2
    assert json.loads(submit(base, FIRST, first, operation, batch))["status"] == "completed"
    submit(base, FIRST, first, operation, {"table": "items", "rows": [row(4, "four")]}, expected=409)
    code, body = cell.call(base, "GET", FIRST, f"/writes/{operation}", peer)
    cell.expect(code, 401, body)
    assert values(client, "SELECT COUNT(*) FROM fence_test.items WHERE id IN (2,3); SELECT n FROM fence_test.effects") == ["0", "2"]
    assert all("three" not in path.read_text() and "two" not in path.read_text()
               for path in journal.glob("*.json"))
    return operation, batch


def interrupted(binary, root, socket_path, client, first, peer, process, log, base):
    subprocess.run(client + ["-e", "CREATE TRIGGER fence_test.slow_delete BEFORE DELETE ON "
                            "fence_test.items FOR EACH ROW SET @slow = SLEEP(5)"], check=True)
    operation = "c" * 32
    batch = {"table": "items", "rows": [row(4, "four")]}
    submit(base, FIRST, first, operation, batch)
    peer_id = "d" * 32
    submit(base, PEER, peer, peer_id, {"table": "items", "rows": [row(1, "peer")]})
    assert cell.wait_completed(base, PEER, peer_id, peer)["status"] == "completed"
    assert cell.status(base, FIRST, operation, first)["status"] == "unconfirmed"
    process.kill(); process.wait(timeout=10); log.close()
    process, log, base = tracked.start(binary, root, socket_path, [FIRST, PEER])
    assert json.loads(submit(base, FIRST, first, operation, batch))["status"] == "unconfirmed"
    time.sleep(7)
    result = values(client, "SELECT COUNT(*) FROM fence_test.items WHERE id=4; SELECT n FROM fence_test.effects")
    assert result in (["1", "2"], ["0", "3"]), result
    assert json.loads(submit(base, FIRST, first, operation, batch))["status"] == "unconfirmed"
    return process, log, base


def main():
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="t4panel-tracked-batch-") as temporary:
        root = Path(temporary)
        root.chmod(0o755)
        copied = root / "t4panel-agent"
        shutil.copyfile(binary, copied)
        copied.chmod(0o755)
        journal = root / "journal"
        journal.mkdir(mode=0o700)
        os.chown(journal, tracked.AGENT.pw_uid, tracked.AGENT.pw_gid)
        marker = journal / ".initialized"
        marker.write_bytes(b"t4panel-write-journal-v1\n")
        marker.chmod(0o600)
        os.chown(marker, tracked.AGENT.pw_uid, tracked.AGENT.pw_gid)
        database, socket_path, client = tracked.fixture.start_database(root)
        process = log = None
        try:
            process, log, base = tracked.start(copied, root, socket_path, [FIRST, PEER])
            first, peer = tracked.grant(FIRST), tracked.grant(PEER)
            operation, batch = exercise(base, client, first, peer, journal)
            process, log, base = interrupted(copied, root, socket_path, client, first, peer, process, log, base)
            assert json.loads(submit(base, FIRST, first, operation, batch))["status"] == "completed"
        finally:
            if process and process.poll() is None:
                process.kill(); process.wait(timeout=10)
            if log and not log.closed:
                log.close()
            database.terminate(); database.wait(timeout=15)
    print("tracked batch deletes: rollback, deduplication, peer isolation and interrupted outcomes passed")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: test-tracked-batch-http.py AGENT_BINARY")
    main()
