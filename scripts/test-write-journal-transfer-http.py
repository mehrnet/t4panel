#!/usr/bin/env python3
"""Rehearse write-journal transfer with real agents and disposable MariaDB."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tracked = load('tracked', 'test-tracked-write-http.py')
fixture = load('transfer_fixture', 'test-write-journal-transfer.py')
BOT, PEER = tracked.FIRST, tracked.PEER


def blocked_start(binary, root, socket_path):
    env = {key: value for key, value in os.environ.items() if not key.startswith('T4PANEL_AGENT_')}
    env.update({'T4PANEL_AGENT_LISTEN': '127.0.0.1:0', 'T4PANEL_AGENT_TOKEN': tracked.TOKEN,
                'T4PANEL_AGENT_ZONE': tracked.ZONE, 'T4PANEL_AGENT_GRANT_KEY': tracked.KEY.hex(),
                'T4PANEL_AGENT_WRITE_JOURNAL': str(root / 'journal'),
                'T4PANEL_AGENT_DATABASES': json.dumps({BOT: [str(socket_path), 'fence_test', 'fence', 'fixture']})})
    process = subprocess.Popen([str(binary), 'serve'], env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, preexec_fn=tracked.drop_privileges)
    try:
        _stdout, stderr = process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill(); process.communicate()
        raise AssertionError('agent started with an incomplete journal import')
    assert process.returncode != 0 and b'write journal import is incomplete' in stderr


def exercise(binary, root, socket_path, client):
    source, target = root / 'source', root / 'target'
    source.mkdir(mode=0o755); target.mkdir(mode=0o755)
    fixture.journal(source / 'journal'); fixture.journal(target / 'journal')
    operation, sql = 'a' * 32, 'UPDATE items SET value=CAST(value AS UNSIGNED)+1 WHERE id=1'
    first, peer = tracked.grant(BOT), tracked.grant(PEER)
    subprocess.run(client + ['-e', "UPDATE fence_test.items SET value='0' WHERE id=1"], check=True)
    source_process = source_log = target_process = target_log = None
    try:
        source_process, source_log, base = tracked.start(binary, source, socket_path, [BOT, PEER])
        code, body = tracked.submit(base, first, operation, sql)
        tracked.worktrees.expect(code, 202, body)
        assert tracked.await_status(base, operation, first, 'completed')['affectedRows'] == 1
        fixture.denied(lambda: fixture.export(source / 'journal'))
        source_process.terminate(); source_process.wait(timeout=10); source_log.close()
        source_process = source_log = None
        snapshot = fixture.export(source / 'journal')
        fixture.populate(target / 'journal', fixture.entry(PEER, 'f' * 32, 'completed', 4))
        snapshot_file = root / 'snapshot.json'
        snapshot_file.write_bytes(snapshot)
        crash = Path(__file__).with_name('test-write-journal-transfer-crash.py')
        result = subprocess.run([sys.executable, str(crash), str(target / 'journal'),
                                 str(snapshot_file), 'record_linked'], timeout=15, check=False)
        assert result.returncode == 73
        blocked_start(binary, target, socket_path)
        assert fixture.apply(target / 'journal', snapshot)['safeToActivate'] is False
        target_process, target_log, base = tracked.start(binary, target, socket_path, [BOT, PEER])
        assert tracked.read(base, BOT, operation, first)['status'] == 'completed'
        code, body = tracked.submit(base, first, operation, sql)
        tracked.worktrees.expect(code, 202, body)
        assert json.loads(body)['status'] == 'completed' and tracked.query_value(client) == '1'
        code, body = tracked.submit(base, first, operation, 'DELETE FROM items')
        tracked.worktrees.expect(code, 409, body)
        assert tracked.read(base, PEER, 'f' * 32, peer)['affectedRows'] == 4
        tracked.read(base, PEER, 'f' * 32, first, 401)
        fixture.denied(lambda: fixture.apply(target / 'journal', snapshot))
    finally:
        for process, log in ((source_process, source_log), (target_process, target_log)):
            if process and process.poll() is None:
                process.kill(); process.wait(timeout=10)
            if log and not log.closed:
                log.close()


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.environ.get('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent binary')
    with tempfile.TemporaryDirectory(prefix='t4-write-transfer-http-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        database, socket_path, client = tracked.fixture.start_database(root)
        try:
            exercise(binary, root, socket_path, client)
        finally:
            database.terminate(); database.wait(timeout=15)
    print('write journal transfer: real agent restart, duplicate denial and peer isolation passed')


if __name__ == '__main__':
    main()
