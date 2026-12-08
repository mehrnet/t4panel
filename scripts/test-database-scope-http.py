#!/usr/bin/env python3
"""Exercise grant checks against a disposable database and two bot sessions."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

spec = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-tracked-write-http.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
FIRST, PEER = fixture.FIRST, fixture.PEER


def sql(client, statement):
    subprocess.run(client + ['-e', statement], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def request(base, bot, grant, expected, method='GET', suffix='', body=None):
    code, raw = fixture.worktrees.call(base, method, f'/v1/database/{bot}{suffix}', grant, body)
    fixture.worktrees.expect(code, expected, raw)
    return raw


def scoped_checks(base, client):
    first, peer = fixture.grant(FIRST), fixture.grant(PEER)
    request(base, FIRST, first, 200)
    request(base, PEER, peer, 200)
    request(base, FIRST, peer, 401)
    request(base, FIRST, first, 200, 'POST', '/query', {'sql': 'SELECT * FROM items'})
    request(base, FIRST, first, 422, 'POST', '/query', {'sql': 'SELECT * FROM peer_test.items'})
    cases = [
        ("GRANT SELECT ON `peer\\_test`.* TO 'fence'@'localhost'",
         "REVOKE SELECT ON `peer\\_test`.* FROM 'fence'@'localhost'"),
        ("GRANT SELECT ON fence_test.* TO 'fence'@'localhost'",
         "REVOKE SELECT ON fence_test.* FROM 'fence'@'localhost'"),
        ("GRANT SELECT ON *.* TO 'fence'@'localhost'",
         "REVOKE SELECT ON *.* FROM 'fence'@'localhost'"),
        ("CREATE ROLE fixture_role; GRANT SELECT ON `peer\\_test`.* TO fixture_role; "
         "GRANT fixture_role TO 'fence'@'localhost'",
         "REVOKE fixture_role FROM 'fence'@'localhost'; DROP ROLE fixture_role"),
        ("GRANT SELECT ON `peer\\_test`.* TO PUBLIC", "REVOKE SELECT ON `peer\\_test`.* FROM PUBLIC"),
        ("GRANT SELECT ON `fence\\_test`.* TO PUBLIC", "REVOKE SELECT ON `fence\\_test`.* FROM PUBLIC"),
    ]
    for index, (grant, revoke) in enumerate(cases):
        sql(client, grant)
        print(f'checking grant case {index}', flush=True)
        grants = subprocess.check_output(client + ['-N', '-e', "SHOW GRANTS FOR 'fence'@'localhost'"], text=True)
        print([line.split(' TO ', 1)[0] for line in grants.splitlines()], flush=True)
        request(base, FIRST, first, 503)
        request(base, FIRST, first, 503, 'POST', '/query', {'sql': 'SELECT * FROM items'})
        if index == 0:
            unsafe_write_checks(base, first)
        if 'PUBLIC' not in grant:
            request(base, PEER, peer, 200)
        sql(client, revoke)
        request(base, FIRST, first, 200)
        request(base, PEER, peer, 200)
    table_grant_checks(base, client, first)


def unsafe_write_checks(base, grant):
    request(base, FIRST, grant, 503, 'PUT', body={
        'table': 'items', 'column': 'value', 'key': '1', 'expected': 'initial', 'value': 'unsafe'})
    request(base, FIRST, grant, 503, 'POST', '/rows', {
        'action': 'insert', 'table': 'items', 'values': {'id': '2', 'value': 'unsafe'}})
    request(base, FIRST, grant, 503, 'POST', '/rows/batch-delete', {
        'table': 'items', 'rows': [{'id': '1', 'value': 'initial'}]})
    request(base, FIRST, grant, 503, 'POST', '/query', {
        'sql': "UPDATE items SET value='unsafe'", 'confirm_write': True})
    request(base, FIRST, grant, 503, 'GET', '/export?table=items')
    operation = 'a' * 32
    code, raw = fixture.submit(base, grant, operation, "UPDATE items SET value='unsafe'")
    fixture.worktrees.expect(code, 202, raw)
    assert fixture.await_status(base, operation, grant, 'indeterminate')['status'] == 'indeterminate'


def table_grant_checks(base, client, first):
    sql(client, "REVOKE ALL PRIVILEGES ON `fence\\_test`.* FROM 'fence'@'localhost'; "
                "GRANT SELECT ON fence_test.items TO 'fence'@'localhost'")
    request(base, FIRST, first, 200)
    raw = request(base, FIRST, first, 200, 'POST', '/query', {'sql': 'SELECT * FROM items'})
    assert json.loads(raw)['rows'] == [['1', 'initial']]
    sql(client, "GRANT SELECT ON peer_test.items TO 'fence'@'localhost'")
    request(base, FIRST, first, 503)
    sql(client, "REVOKE SELECT ON peer_test.items FROM 'fence'@'localhost'")
    request(base, FIRST, first, 200)


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 2:
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4panel-database-scope-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        journal = root / 'journal'
        journal.mkdir(mode=0o700)
        os.chown(journal, fixture.AGENT.pw_uid, fixture.AGENT.pw_gid)
        marker = journal / '.initialized'
        marker.write_bytes(b't4panel-write-journal-v1\n')
        marker.chmod(0o600)
        os.chown(marker, fixture.AGENT.pw_uid, fixture.AGENT.pw_gid)
        database, socket, client = fixture.fixture.start_database(root)
        process = log = None
        try:
            process, log, base = fixture.start(binary, root, socket, [FIRST, PEER])
            scoped_checks(base, client)
        finally:
            if process and process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            if log:
                log.close()
            database.terminate()
            database.wait(timeout=15)
    print('database grants: scoped access, wildcard, foreign, global, role and PUBLIC denial passed')


if __name__ == '__main__':
    main()
