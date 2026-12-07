#!/usr/bin/env python3
"""Exercise durable inline cell writes through the packaged agent."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


SPEC = importlib.util.spec_from_file_location("tracked", Path(__file__).with_name("test-tracked-write-http.py"))
tracked = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tracked)
FIRST, PEER = tracked.FIRST, tracked.PEER


def call(base, method, bot, suffix, grant, body=None):
    return tracked.worktrees.call(base, method, f"/v1/database/{bot}{suffix}", grant, body)


def expect(status, expected, body):
    tracked.worktrees.expect(status, expected, body)


def status(base, bot, operation, grant):
    code, body = call(base, "GET", bot, f"/writes/{operation}", grant)
    expect(code, 200, body)
    return json.loads(body)


def wait_completed(base, bot, operation, grant):
    for _ in range(100):
        result = status(base, bot, operation, grant)
        if result["status"] != "unconfirmed":
            return result
        time.sleep(.1)
    raise AssertionError("tracked cell write did not finish")


def submit(base, bot, grant, operation, edit, expected=202):
    code, body = call(base, "POST", bot, "/writes/cell", grant,
                      {"operationId": operation, "edit": edit})
    expect(code, expected, body)
    return body


def exercise(base, client, first, peer):
    code, body = call(base, "GET", FIRST, "/writes", first)
    expect(code, 200, body)
    assert json.loads(body) == {"botId": FIRST, "available": True, "cellAvailable": True}
    code, body = call(base, "GET", PEER, "/writes", first)
    expect(code, 401, body)
    code, body = call(base, "POST", PEER, "/writes/cell", peer,
                      {"operationId": "f" * 32, "edit": {"table": "items", "column": "value",
                       "key": "1", "expected": "peer", "value": "blocked"}})
    expect(code, 403, body)

    edit = {"table": "items", "column": "value", "key": "1", "expected": "initial", "value": "edited"}
    operation = "a" * 32
    submit(base, FIRST, first, operation, edit)
    result = wait_completed(base, FIRST, operation, first)
    assert result["status"] == "completed" and result["affectedRows"] == 1
    duplicate = json.loads(submit(base, FIRST, first, operation, edit))
    assert duplicate["status"] == "completed" and duplicate["affectedRows"] == 1
    changed = {**edit, "value": "changed"}
    code, body = call(base, "POST", FIRST, "/writes/cell", first,
                      {"operationId": operation, "edit": changed})
    expect(code, 409, body)
    stale = {**edit, "expected": "initial", "value": "stale"}
    stale_result = "b" * 32
    submit(base, FIRST, first, stale_result, stale)
    result = wait_completed(base, FIRST, stale_result, first)
    assert result["status"] == "completed" and result["affectedRows"] == 0
    value = subprocess.check_output(client + ["-N", "-e", "SELECT value FROM fence_test.items WHERE id=1"], text=True)
    assert value.strip() == "edited"


def main():
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="t4panel-tracked-cell-") as temporary:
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
            process, log, base = tracked.start(copied, root, socket_path)
            exercise(base, client, tracked.grant(FIRST), tracked.grant(PEER))
        finally:
            if process and process.poll() is None:
                process.kill(); process.wait(timeout=10)
            if log and not log.closed:
                log.close()
            database.terminate(); database.wait(timeout=15)
    print("tracked cell writes: deduplication, stale edits, cross-bot denial and recovery passed")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: test-tracked-cell-http.py AGENT_BINARY")
    main()
