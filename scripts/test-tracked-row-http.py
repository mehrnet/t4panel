#!/usr/bin/env python3
"""Exercise tracked single-row writes with disposable MariaDB and agents."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

SPEC = importlib.util.spec_from_file_location('cell', Path(__file__).with_name('test-tracked-cell-http.py'))
cell = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cell)
tracked = cell.tracked
FIRST, PEER = tracked.FIRST, tracked.PEER


def change(action, key, value, table='items'):
    return {'action': action, 'table': table, 'values': {'id': str(key), 'value': value}}


def submit(base, bot, grant, operation, row, *, confirm=True, expected=202):
    code, body = cell.call(base, 'POST', bot, '/writes/row', grant,
                           {'operationId': operation, 'change': row, 'confirmWrite': confirm})
    cell.expect(code, expected, body)
    return json.loads(body) if expected == 202 else None


def values(client, sql):
    return subprocess.check_output(client + ['-N', '-e', sql], text=True).splitlines()


def exercise(base, client, first, peer, journal):
    subprocess.run(client + ['-e', 'CREATE TABLE fence_test.effects (n INT NOT NULL); '
                            'INSERT INTO fence_test.effects VALUES (0); '
                            'CREATE TRIGGER fence_test.counted_insert AFTER INSERT ON fence_test.items '
                            'FOR EACH ROW UPDATE fence_test.effects SET n=n+1; '
                            'CREATE TABLE fence_test.nontransactional '
                            '(id INT PRIMARY KEY, value TEXT) ENGINE=MyISAM'], check=True)
    insert = change('insert', 21, 'sensitive-fixture-value')
    submit(base, FIRST, first, 'a' * 32, insert, confirm=False, expected=403)
    submit(base, PEER, first, 'a' * 32, insert, expected=401)
    submit(base, FIRST, first, 'a' * 32, change('update', 21, 'x'), expected=400)
    submit(base, FIRST, first, 'bad-id', insert, expected=400)
    with ThreadPoolExecutor(max_workers=8) as pool:
        calls = list(pool.map(lambda _: cell.call(base, 'POST', FIRST, '/writes/row', first,
                            {'operationId': 'a' * 32, 'change': insert, 'confirmWrite': True}), range(8)))
    assert all(code in (202, 503) for code, _ in calls), calls
    result = cell.wait_completed(base, FIRST, 'a' * 32, first)
    assert result['status'] == 'completed' and result['affectedRows'] == 1
    assert submit(base, FIRST, first, 'a' * 32, insert)['status'] == 'completed'
    submit(base, FIRST, first, 'a' * 32, change('insert', 22, 'other'), expected=409)
    code, body = cell.call(base, 'POST', FIRST, '/writes', first,
                           {'operationId': 'a' * 32, 'sql': 'DELETE FROM items', 'confirmWrite': True})
    cell.expect(code, 409, body)
    code, body = cell.call(base, 'GET', FIRST, '/writes/' + 'a' * 32, peer)
    cell.expect(code, 401, body)
    assert values(client, 'SELECT COUNT(*) FROM fence_test.items WHERE id=21; '
                          'SELECT n FROM fence_test.effects') == ['1', '1']
    assert all('sensitive-fixture-value' not in p.read_text() for p in journal.glob('*.json'))


def reject_nontransactional_and_stale(base, client, first):
    submit(base, FIRST, first, 'b' * 32, change('insert', 1, 'x', 'nontransactional'))
    assert cell.wait_completed(base, FIRST, 'b' * 32, first)['status'] == 'indeterminate'
    assert values(client, 'SELECT COUNT(*) FROM fence_test.nontransactional') == ['0']
    submit(base, FIRST, first, 'c' * 32, change('delete', 21, 'stale'))
    assert cell.wait_completed(base, FIRST, 'c' * 32, first)['status'] == 'indeterminate'
    assert values(client, 'SELECT COUNT(*) FROM fence_test.items WHERE id=21') == ['1']
    submit(base, FIRST, first, 'd' * 32, change('delete', 21, 'sensitive-fixture-value'))
    result = cell.wait_completed(base, FIRST, 'd' * 32, first)
    assert result['status'] == 'completed' and result['affectedRows'] == 1
    assert values(client, 'SELECT COUNT(*) FROM fence_test.items WHERE id=21') == ['0']


def metadata_lock(base, client, first):
    subprocess.run(client + ['-e', 'CREATE TABLE fence_test.lock_test '
                            '(id INT PRIMARY KEY, value TEXT) ENGINE=InnoDB; '
                            'CREATE TRIGGER fence_test.lock_wait BEFORE INSERT ON fence_test.lock_test '
                            "FOR EACH ROW SET @slow = IF(GET_LOCK('t4panel-row-fixture', 0), SLEEP(5), SLEEP(5))"],
                   check=True)
    row = change('insert', 40, 'locked', 'lock_test')
    submit(base, FIRST, first, '1' * 32, row)
    for _ in range(100):
        if values(client, "SELECT IS_USED_LOCK('t4panel-row-fixture') IS NOT NULL") == ['1']:
            break
        time.sleep(.05)
    else:
        raise AssertionError('row write did not enter the trigger')
    ddl = subprocess.Popen(client + ['-e', 'ALTER TABLE fence_test.lock_test ENGINE=MyISAM'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(50):
            waiting = values(client, 'SELECT COUNT(*) FROM information_schema.PROCESSLIST '
                             "WHERE STATE='Waiting for table metadata lock' "
                             "AND INFO='ALTER TABLE fence_test.lock_test ENGINE=MyISAM'")
            if waiting == ['1']:
                break
            assert ddl.poll() is None, 'engine changed while the row transaction was in flight'
            time.sleep(.05)
        else:
            raise AssertionError('engine change did not reach the metadata lock')
        result = cell.wait_completed(base, FIRST, '1' * 32, first)
        assert result['status'] == 'completed' and result['affectedRows'] == 1
        _, error = ddl.communicate(timeout=10)
        assert ddl.returncode == 0, error
    finally:
        if ddl.poll() is None:
            ddl.kill(); ddl.wait(timeout=10)
    assert values(client, 'SELECT COUNT(*) FROM fence_test.lock_test; '
                          "SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA='fence_test' "
                          "AND TABLE_NAME='lock_test'") == ['1', 'MyISAM']


def interrupted(binary, root, socket_path, client, first, peer, process, log, base):
    subprocess.run(client + ['-e', 'CREATE TRIGGER fence_test.slow_insert BEFORE INSERT ON '
                            'fence_test.items FOR EACH ROW SET @slow = SLEEP(5)'], check=True)
    row = change('insert', 30, 'slow')
    submit(base, FIRST, first, 'e' * 32, row)
    submit(base, PEER, peer, 'f' * 32, change('insert', 30, 'peer'))
    assert cell.wait_completed(base, PEER, 'f' * 32, peer)['status'] == 'completed'
    assert cell.status(base, FIRST, 'e' * 32, first)['status'] == 'unconfirmed'
    process.kill(); process.wait(timeout=10); log.close()
    process, log, base = tracked.start(binary, root, socket_path, [FIRST, PEER])
    assert submit(base, FIRST, first, 'e' * 32, row)['status'] == 'unconfirmed'
    time.sleep(7)
    count = values(client, 'SELECT COUNT(*) FROM fence_test.items WHERE id=30')
    assert count in (['0'], ['1']), count
    assert submit(base, FIRST, first, 'e' * 32, row)['status'] == 'unconfirmed'
    assert values(client, 'SELECT COUNT(*) FROM peer_test.items WHERE id=30') == ['1']
    return process, log


def main():
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix='t4panel-tracked-row-') as temporary:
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
            first, peer = tracked.grant(FIRST), tracked.grant(PEER)
            process, log, base = tracked.start(copied, root, socket_path)
            submit(base, PEER, peer, 'a' * 32, change('insert', 21, 'blocked'), expected=403)
            process.kill(); process.wait(timeout=10); log.close()
            process, log, base = tracked.start(copied, root, socket_path, [FIRST, PEER])
            exercise(base, client, first, peer, journal)
            reject_nontransactional_and_stale(base, client, first)
            metadata_lock(base, client, first)
            process, log = interrupted(copied, root, socket_path, client, first, peer, process, log, base)
        finally:
            if process and process.poll() is None:
                process.kill(); process.wait(timeout=10)
            if log and not log.closed:
                log.close()
            database.terminate(); database.wait(timeout=15)
    print('tracked row writes: authorization, atomicity, retries, interruption and peer isolation passed')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: test-tracked-row-http.py AGENT_BINARY')
    main()
