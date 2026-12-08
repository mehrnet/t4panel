#!/usr/bin/env python3
"""Exercise durable table imports on disposable MariaDB through the agent."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

SPEC = importlib.util.spec_from_file_location('cell', Path(__file__).with_name('test-tracked-cell-http.py'))
cell = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cell)
tracked = cell.tracked
FIRST, PEER = tracked.FIRST, tracked.PEER


def export(key, value):
    body = ('-- t4panel: single InnoDB table; triggers and other database objects are excluded\n'
            f"INSERT INTO `items` (`id`,`value`) VALUES (UNHEX('{str(key).encode().hex()}'),"
            f"UNHEX('{value.encode().hex()}'));\n")
    return body + f'-- t4panel-end rows=1 sha256={hashlib.sha256(body.encode()).hexdigest()}\n'


def submit(base, bot, grant, operation, sql, *, table='items', confirm=True, expected=202):
    payload = {'operationId': operation, 'table': table, 'sql': sql, 'confirmImport': confirm}
    code, body = cell.call(base, 'POST', bot, '/writes/table-import', grant, payload)
    cell.expect(code, expected, body)
    return body


def values(client, sql):
    return subprocess.check_output(client + ['-N', '-e', sql], text=True).splitlines()


def exercise(base, client, first, peer, journal):
    subprocess.run(client + ['-e', 'CREATE TABLE fence_test.effects (n INT NOT NULL); '
                            'INSERT INTO fence_test.effects VALUES (0); '
                            'CREATE TRIGGER fence_test.counted_insert AFTER INSERT ON fence_test.items '
                            'FOR EACH ROW UPDATE fence_test.effects SET n=n+1'], check=True)
    sql = export(2, 'private-import-value')
    submit(base, FIRST, first, 'a' * 32, sql, confirm=False, expected=403)
    submit(base, PEER, first, 'a' * 32, sql, expected=401)
    submit(base, FIRST, first, '../bad', sql, expected=400)
    operation = 'a' * 32
    with ThreadPoolExecutor(max_workers=8) as pool:
        calls = list(pool.map(lambda _: cell.call(base, 'POST', FIRST, '/writes/table-import', first,
                          {'operationId': operation, 'table': 'items', 'sql': sql, 'confirmImport': True}), range(8)))
    assert all(code in (202, 503) for code, _ in calls), calls
    result = cell.wait_completed(base, FIRST, operation, first)
    assert result['status'] == 'completed' and result['affectedRows'] == 1
    assert json.loads(submit(base, FIRST, first, operation, sql))['status'] == 'completed'
    submit(base, FIRST, first, operation, export(3, 'changed'), expected=409)
    submit(base, FIRST, first, operation, sql, table='other', expected=409)
    code, body = cell.call(base, 'POST', FIRST, '/writes', first,
                           {'operationId': operation, 'sql': 'DELETE FROM items', 'confirmWrite': True})
    cell.expect(code, 409, body)
    code, body = cell.call(base, 'GET', FIRST, f'/writes/{operation}', peer)
    cell.expect(code, 401, body)
    assert values(client, 'SELECT COUNT(*) FROM fence_test.items WHERE id=2; SELECT n FROM fence_test.effects') == ['1', '1']
    assert all('private-import-value' not in path.read_text() and sql not in path.read_text()
               for path in journal.glob('*.json'))
    submit(base, FIRST, first, 'b' * 32, 'not a valid export')
    assert cell.wait_completed(base, FIRST, 'b' * 32, first)['status'] == 'indeterminate'
    return operation, sql


def interrupted(binary, root, socket_path, client, first, peer, process, log, base):
    subprocess.run(client + ['-e', 'CREATE TRIGGER fence_test.slow_insert BEFORE INSERT ON '
                            'fence_test.items FOR EACH ROW SET @slow = SLEEP(5)'], check=True)
    operation, sql = 'c' * 32, export(3, 'pending')
    submit(base, FIRST, first, operation, sql)
    assert cell.status(base, FIRST, operation, first)['status'] == 'unconfirmed'
    peer_operation = 'd' * 32
    submit(base, PEER, peer, peer_operation, export(4, 'peer'))
    assert cell.wait_completed(base, PEER, peer_operation, peer)['status'] == 'completed'
    process.kill(); process.wait(timeout=10); log.close()
    process, log, base = tracked.start(binary, root, socket_path, [FIRST, PEER])
    assert json.loads(submit(base, FIRST, first, operation, sql))['status'] == 'unconfirmed'
    time.sleep(7)
    actual = values(client, 'SELECT COUNT(*) FROM fence_test.items WHERE id=3; SELECT n FROM fence_test.effects')
    assert actual in (['0', '1'], ['1', '2']), actual
    assert json.loads(submit(base, FIRST, first, operation, sql))['status'] == 'unconfirmed'
    assert values(client, 'SELECT COUNT(*) FROM fence_test.items WHERE id=3; SELECT n FROM fence_test.effects') == actual
    return process, log, base


def bounded_uploads(base, token):
    host, port = base.removeprefix('http://').split(':')
    sockets = []
    def hold(bot, suffix):
        connection = socket.create_connection((host, int(port)), timeout=3)
        sockets.append(connection)
        request = (f'POST /v1/database/{bot}/{suffix} HTTP/1.1\r\nHost: fixture\r\n'
                   f'Authorization: Bearer {tracked.grant(bot)}\r\nContent-Type: application/json\r\n'
                   'Content-Length: 100\r\nConnection: close\r\n\r\n{')
        connection.sendall(request.encode())
    try:
        hold(FIRST, 'table-import')
        time.sleep(.5)
        submit(base, FIRST, token, 'e' * 32, 'invalid', expected=503)
        peer = tracked.grant(PEER)
        submit(base, PEER, peer, 'e' * 32, 'invalid')
        assert cell.wait_completed(base, PEER, 'e' * 32, peer)['status'] == 'indeterminate'
        for bot in (PEER, '7654321098', '7654321099'):
            hold(bot, 'writes/table-import')
        time.sleep(.5)
        other = '7654321100'
        submit(base, other, tracked.grant(other), 'f' * 32, 'invalid', expected=503)
        code, body = cell.call(base, 'POST', FIRST, '/writes/table-import', None,
                               {'operationId': 'e' * 32, 'table': 'items', 'sql': 'invalid', 'confirmImport': True})
        cell.expect(code, 401, body)
        code, body = cell.call(base, 'GET', FIRST, '/writes/history', token)
        cell.expect(code, 200, body)
    finally:
        for connection in sockets:
            connection.close()
    for _ in range(50):
        code, body = cell.call(base, 'POST', FIRST, '/writes/table-import', token,
                               {'operationId': 'f' * 32, 'table': 'items', 'sql': 'invalid', 'confirmImport': True})
        if code != 503:
            break
        time.sleep(.1)
    cell.expect(code, 202, body)
    assert cell.wait_completed(base, FIRST, 'f' * 32, token)['status'] == 'indeterminate'


def main():
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix='t4panel-tracked-import-') as temporary:
        root = Path(temporary)
        root.chmod(0o755)
        copied = root / 't4panel-agent'
        shutil.copyfile(binary, copied)
        copied.chmod(0o755)
        journal = root / 'journal'
        journal.mkdir(mode=0o700)
        os.chown(journal, tracked.AGENT.pw_uid, tracked.AGENT.pw_gid)
        marker = journal / '.initialized'
        marker.write_bytes(b't4panel-write-journal-v1\n')
        marker.chmod(0o600)
        os.chown(marker, tracked.AGENT.pw_uid, tracked.AGENT.pw_gid)
        database, socket_path, client = tracked.fixture.start_database(root)
        process = log = None
        try:
            process, log, base = tracked.start(copied, root, socket_path, [FIRST, PEER])
            first, peer = tracked.grant(FIRST), tracked.grant(PEER)
            operation, sql = exercise(base, client, first, peer, journal)
            bounded_uploads(base, first)
            process, log, base = interrupted(copied, root, socket_path, client, first, peer, process, log, base)
            assert json.loads(submit(base, FIRST, first, operation, sql))['status'] == 'completed'
            process.kill(); process.wait(timeout=10); log.close()
            process, log, base = tracked.start(copied, root, socket_path, [FIRST])
            submit(base, PEER, peer, 'e' * 32, export(5, 'blocked'), expected=403)
        finally:
            if process and process.poll() is None:
                process.kill(); process.wait(timeout=10)
            if log and not log.closed:
                log.close()
            database.terminate(); database.wait(timeout=15)
    print('tracked table imports: deduplication, peer isolation and interrupted outcomes passed')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: test-tracked-import-http.py AGENT_BINARY')
    main()
