#!/usr/bin/env python3
"""Exercise durable SQL writes against an isolated agent and MariaDB."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import subprocess
import sys
import tempfile
import time


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fixture = load("write_fence_fixture", "test-mutation-fence-http.py")
worktrees = fixture.worktrees
FIRST, PEER = fixture.BOTS
ZONE = "ci-fixture"
KEY = bytes(range(32))
TOKEN = "ab" * 32
AGENT = pwd.getpwnam("nobody")


def drop_privileges():
    os.setgroups([])
    os.setgid(AGENT.pw_gid)
    os.setuid(AGENT.pw_uid)


def start(binary, root, socket_path, editable=None):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    env = {key: value for key, value in os.environ.items() if not key.startswith("T4PANEL_AGENT_")}
    env.update({"T4PANEL_AGENT_LISTEN": f"127.0.0.1:{port}", "T4PANEL_AGENT_TOKEN": TOKEN,
                "T4PANEL_AGENT_ZONE": ZONE, "T4PANEL_AGENT_GRANT_KEY": KEY.hex(),
                "T4PANEL_AGENT_WRITE_JOURNAL": str(root / "journal"),
                "T4PANEL_AGENT_DATABASES": json.dumps({
                    FIRST: [str(socket_path), "fence_test", "fence", "fixture"],
                    PEER: [str(socket_path), "peer_test", "peer", "fixture"]})})
    if editable is None:
        env["T4PANEL_AGENT_DATABASE_EDIT_BOT"] = FIRST
    else:
        env["T4PANEL_AGENT_DATABASE_EDIT_BOTS"] = json.dumps(editable)
    log = tempfile.TemporaryFile()
    process = subprocess.Popen([str(binary), "serve"], env=env, stdout=log, stderr=subprocess.STDOUT,
                               preexec_fn=drop_privileges)
    base = f"http://127.0.0.1:{port}"
    worktrees.wait_ready(process, base, TOKEN, log)
    return process, log, base


def grant(bot):
    expiry = int(time.time()) + 600
    return worktrees.token(f"zone:{bot}:{ZONE}:{expiry}:{expiry}", KEY)


def call(base, method, bot, suffix, token, body=None):
    return worktrees.call(base, method, f"/v1/database/{bot}/writes{suffix}", token, body)


def read(base, bot, operation, token, expected=200):
    code, raw = call(base, "GET", bot, f"/{operation}", token)
    worktrees.expect(code, expected, raw)
    return json.loads(raw) if expected == 200 else None


def await_status(base, operation, token, status):
    for _ in range(150):
        record = read(base, FIRST, operation, token)
        if record["status"] == status:
            return record
        time.sleep(.1)
    raise AssertionError(f"write never reached {status}")


def submit(base, token, operation, sql):
    return call(base, "POST", FIRST, "", token,
                {"operationId": operation, "sql": sql, "confirmWrite": True})


def query_value(client):
    return subprocess.check_output(client + ["-N", "-e", "SELECT value FROM fence_test.items WHERE id=1"], text=True).strip()


def initial_checks(base, first, peer):
    operation = "a" * 32
    sql = "UPDATE items SET value=CAST(value AS UNSIGNED)+1 WHERE id=1"
    code, body = call(base, "GET", FIRST, "", first)
    worktrees.expect(code, 200, body)
    assert json.loads(body) == {"botId": FIRST, "available": True, "cellAvailable": True, "batchAvailable": True, "importAvailable": True, "rowAvailable": True}
    code, body = call(base, "GET", FIRST, "", peer)
    worktrees.expect(code, 401, body)
    code, body = call(base, "GET", PEER, "", peer)
    worktrees.expect(code, 200, body)
    assert json.loads(body) == {"botId": PEER, "available": False, "cellAvailable": False, "batchAvailable": False, "importAvailable": False, "rowAvailable": False}
    read(base, FIRST, operation, peer, 401)
    code, body = call(base, 'GET', FIRST, '/history', peer)
    worktrees.expect(code, 401, body)
    code, body = call(base, 'GET', FIRST, '/history', first)
    worktrees.expect(code, 200, body)
    assert json.loads(body) == {'botId': FIRST, 'operationIds': [], 'limit': 512}
    code, body = call(base, "POST", PEER, "", first, {"operationId": operation, "sql": sql, "confirmWrite": True})
    worktrees.expect(code, 401, body)
    code, body = call(base, "POST", PEER, "", peer, {"operationId": operation, "sql": sql, "confirmWrite": True})
    worktrees.expect(code, 403, body)
    for payload in ({"operationId": "../bad", "sql": sql, "confirmWrite": True},
                    {"operationId": operation, "sql": "SELECT 1", "confirmWrite": True},
                    {"operationId": operation, "sql": sql, "confirmWrite": False}):
        code, body = call(base, "POST", FIRST, "", first, payload)
        assert code in (400, 403), (code, body)
    return operation, sql


def exercise(base, root, client, first, peer):
    operation, sql = initial_checks(base, first, peer)
    subprocess.run(client + ["-e", "UPDATE fence_test.items SET value='0'; CREATE TRIGGER fence_test.slow_update BEFORE UPDATE ON fence_test.items FOR EACH ROW SET @slow = SLEEP(1)"], check=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: submit(base, first, operation, sql), range(8)))
    assert all(code in (202, 503) for code, _ in results), results
    record = await_status(base, operation, first, "completed")
    assert record["affectedRows"] == 1 and query_value(client) == "1"
    code, raw = call(base, 'GET', FIRST, '/history', first)
    worktrees.expect(code, 200, raw)
    assert json.loads(raw)['operationIds'] == [operation]
    assert sql.encode() not in raw
    code, raw = call(base, 'GET', PEER, '/history', peer)
    worktrees.expect(code, 200, raw)
    assert json.loads(raw)['operationIds'] == []
    code, raw = submit(base, first, operation, "DELETE FROM items")
    worktrees.expect(code, 409, raw)
    assert query_value(client) == "1"
    bad = "b" * 32
    code, raw = submit(base, first, bad, "UPDATE missing_table SET value=1")
    worktrees.expect(code, 202, raw)
    await_status(base, bad, first, "indeterminate")
    assert all("UPDATE" not in path.read_text() for path in (root / "journal").glob("*.json"))
    disconnected(base, first, client, sql)
    capacity(base, first, client)
    os.chmod(root / "journal", 0o755)
    try:
        code, raw = submit(base, first, "e" * 32, sql)
        worktrees.expect(code, 503, raw)
        code, raw = call(base, 'GET', FIRST, '/history', first)
        worktrees.expect(code, 503, raw)
    finally:
        os.chmod(root / "journal", 0o700)
    return operation, sql


def disconnected(base, token, client, sql):
    operation = "d" * 32
    payload = json.dumps({"operationId": operation, "sql": sql, "confirmWrite": True}).encode()
    address = base.removeprefix("http://").split(":")
    with socket.create_connection((address[0], int(address[1])), timeout=3) as connection:
        header = (f"POST /v1/database/{FIRST}/writes HTTP/1.1\r\nHost: fixture\r\n"
                  f"Authorization: Bearer {token}\r\nContent-Type: application/json\r\n"
                  f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n").encode()
        connection.sendall(header + payload)
        assert connection.recv(1), "server did not begin its response"
    await_status(base, operation, token, "completed")
    assert query_value(client) == "2"


def capacity(base, token, client):
    subprocess.run(client + ["-e", "DROP TRIGGER fence_test.slow_update; "
                             "INSERT INTO fence_test.items VALUES (2,'0'),(3,'0'),(4,'0'),(5,'0'); "
                             "CREATE TRIGGER fence_test.slow_update BEFORE UPDATE ON fence_test.items "
                             "FOR EACH ROW SET @slow = SLEEP(8)"], check=True)
    operations = [f"{index:032x}" for index in range(2, 6)]
    def run(pair):
        index, operation = pair
        return submit(base, token, operation, f"UPDATE items SET value='1' WHERE id={index}")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run, zip(range(2, 6), operations)))
    assert all(code == 202 for code, _ in results), results
    code, raw = submit(base, token, "f" * 32, "UPDATE items SET value='unexpected' WHERE id=2")
    worktrees.expect(code, 503, raw)
    read(base, FIRST, "f" * 32, token, 404)
    assert read(base, FIRST, operations[0], token)["status"] == "unconfirmed"
    for operation in operations:
        await_status(base, operation, token, "completed")
    values = subprocess.check_output(client + ["-N", "-e", "SELECT GROUP_CONCAT(value ORDER BY id) FROM fence_test.items WHERE id BETWEEN 2 AND 5"], text=True).strip()
    assert values == "1,1,1,1"


def interrupted(binary, root, socket_path, client, first, process, log, base):
    subprocess.run(client + ["-e", "DROP TRIGGER fence_test.slow_update; CREATE TRIGGER fence_test.slow_update BEFORE UPDATE ON fence_test.items FOR EACH ROW SET @slow = SLEEP(6)"], check=True)
    operation = "c" * 32
    sql = "UPDATE items SET value=CAST(value AS UNSIGNED)+1 WHERE id=1"
    code, raw = submit(base, first, operation, sql)
    worktrees.expect(code, 202, raw)
    assert read(base, FIRST, operation, first)["status"] == "unconfirmed"
    process.kill()
    process.wait(timeout=10)
    log.close()
    process, log, base = start(binary, root, socket_path)
    assert read(base, FIRST, operation, first)["status"] == "unconfirmed"
    code, raw = submit(base, first, operation, sql)
    worktrees.expect(code, 202, raw)
    assert json.loads(raw)["status"] == "unconfirmed"
    time.sleep(8)
    value = query_value(client)
    assert value in ("2", "3"), value
    code, raw = submit(base, first, operation, sql)
    worktrees.expect(code, 202, raw)
    time.sleep(1)
    assert query_value(client) == value, "a replay executed the interrupted statement"
    return process, log, base


def multi_bot_writes(base, client, first, peer):
    subprocess.run(client + ["-e", "DROP TRIGGER fence_test.slow_update; "
                             "UPDATE fence_test.items SET value='first' WHERE id=1; "
                             "UPDATE peer_test.items SET value='peer' WHERE id=1"], check=True)
    for bot, token, other, initial in ((FIRST, first, peer, 'first'), (PEER, peer, first, 'peer')):
        path = f'/v1/database/{bot}'
        code, raw = call(base, 'GET', bot, '', token)
        worktrees.expect(code, 200, raw)
        assert json.loads(raw) == {'botId': bot, 'available': True, 'cellAvailable': True, 'batchAvailable': True, 'importAvailable': True, 'rowAvailable': True}
        code, raw = call(base, 'GET', bot, '', other)
        worktrees.expect(code, 401, raw)
        code, raw = worktrees.call(base, 'PUT', path, other,
                                   {'table': 'items', 'column': 'value', 'key': '1',
                                    'expected': initial, 'value': 'unauthorized'})
        worktrees.expect(code, 401, raw)
        code, raw = worktrees.call(base, 'PUT', path, token,
                                   {'table': 'items', 'column': 'value', 'key': '1',
                                    'expected': initial, 'value': initial + '-edited'})
        worktrees.expect(code, 200, raw)
        row = {'id': '99', 'value': initial + '-row'}
        code, raw = worktrees.call(base, 'POST', path + '/rows', token,
                                   {'action': 'insert', 'table': 'items', 'values': row})
        worktrees.expect(code, 200, raw)
        code, raw = worktrees.call(base, 'POST', path + '/rows/batch-delete', token,
                                   {'table': 'items', 'rows': [row]})
        worktrees.expect(code, 200, raw)
        code, raw = worktrees.call(base, 'POST', path + '/table-import', token,
                                   {'table': 'items', 'sql': 'invalid', 'apply': False})
        assert code in (400, 422), (code, raw)
        operation = ('1' if bot == FIRST else '2') * 32
        sql = "UPDATE items SET value='" + initial + "-tracked' WHERE id=1"
        code, raw = call(base, 'POST', bot, '', token,
                         {'operationId': operation, 'sql': sql, 'confirmWrite': True})
        worktrees.expect(code, 202, raw)
        for _attempt in range(100):
            record = read(base, bot, operation, token)
            if record['status'] == 'completed':
                break
            time.sleep(.1)
        else:
            raise AssertionError('multi-bot tracked write did not complete')
        assert record['affectedRows'] == 1
    values = subprocess.check_output(client + ['-N', '-e',
        'SELECT value FROM fence_test.items WHERE id=1; SELECT value FROM peer_test.items WHERE id=1'], text=True)
    assert values.splitlines() == ['first-tracked', 'peer-tracked']
    code, raw = worktrees.call(base, 'POST', f'/v1/database/{FIRST}/query', first,
                               {'sql': "UPDATE peer_test.items SET value='escaped'", 'confirm_write': True})
    assert code in (403, 422, 503), (code, raw)
    value = subprocess.check_output(client + ['-N', '-e', 'SELECT value FROM peer_test.items WHERE id=1'], text=True)
    assert value.strip() == 'peer-tracked'


def schema_queries(base, client, first, peer):
    path = f'/v1/database/{FIRST}/query'
    statement = 'CREATE TABLE schema_http (id INT PRIMARY KEY, label VARCHAR(32))'
    code, raw = worktrees.call(base, 'POST', path, peer, {'sql': statement, 'confirm_write': True})
    worktrees.expect(code, 401, raw)
    code, raw = worktrees.call(base, 'POST', path, first, {'sql': statement, 'confirm_write': False})
    worktrees.expect(code, 403, raw)
    code, raw = worktrees.call(base, 'POST', path, first, {'sql': statement, 'confirm_write': True})
    worktrees.expect(code, 200, raw)
    assert json.loads(raw)['readOnly'] is False
    code, raw = worktrees.call(base, 'POST', path, first, {
        'sql': 'CREATE TABLE peer_test.schema_http (id INT)', 'confirm_write': True})
    worktrees.expect(code, 422, raw)
    count = subprocess.check_output(client + ['-N', '-e', "SELECT COUNT(*) FROM information_schema.tables "
                                            "WHERE table_schema='peer_test' AND table_name='schema_http'"],
                                    text=True).strip()
    assert count == '0'
    operation = '3' * 32
    sql = 'ALTER TABLE schema_http ADD COLUMN extra INT'
    code, raw = submit(base, first, operation, sql)
    worktrees.expect(code, 202, raw)
    assert await_status(base, operation, first, 'completed')['affectedRows'] == 0
    code, raw = submit(base, first, operation, sql)
    worktrees.expect(code, 202, raw)
    assert json.loads(raw)['status'] == 'completed'
    code, raw = worktrees.call(base, 'POST', path, first, {
        'sql': 'DROP TABLE schema_http', 'confirm_write': True})
    worktrees.expect(code, 200, raw)


def main():
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="t4panel-tracked-sql-") as temporary:
        root = Path(temporary)
        root.chmod(0o755)
        copied_binary = root / "t4panel-agent"
        shutil.copyfile(binary, copied_binary)
        copied_binary.chmod(0o755)
        binary = copied_binary
        (root / "journal").mkdir(mode=0o700)
        os.chown(root / "journal", AGENT.pw_uid, AGENT.pw_gid)
        marker = root / "journal" / ".initialized"
        marker.write_bytes(b"t4panel-write-journal-v1\n")
        marker.chmod(0o600)
        os.chown(marker, AGENT.pw_uid, AGENT.pw_gid)
        database, socket_path, client = fixture.start_database(root)
        process = log = None
        try:
            first, peer = grant(FIRST), grant(PEER)
            process, log, base = start(binary, root, socket_path)
            operation, sql = exercise(base, root, client, first, peer)
            process, log, base = interrupted(binary, root, socket_path, client, first, process, log, base)
            assert read(base, FIRST, operation, first)["status"] == "completed"
            code, raw = submit(base, first, operation, sql)
            worktrees.expect(code, 202, raw)
            assert json.loads(raw)["status"] == "completed"
            process.kill()
            process.wait(timeout=10)
            log.close()
            process, log, base = start(binary, root, socket_path, [FIRST, PEER])
            multi_bot_writes(base, client, first, peer)
            schema_queries(base, client, first, peer)
        finally:
            if process and process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            if log and not log.closed:
                log.close()
            database.terminate()
            database.wait(timeout=15)
    print("tracked SQL writes: isolation, deduplication, durability and interrupted outcomes passed")


if __name__ == "__main__":
    main()
