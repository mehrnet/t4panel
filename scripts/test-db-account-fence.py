#!/usr/bin/env python3
"""Exercise dedicated account fencing with disposable MariaDB on GitHub Actions."""
import importlib.util
import json
import os
from pathlib import Path
import selectors
import signal
import socket as network
import subprocess
import tempfile
import time
from unittest.mock import patch

import t4panel_database_credential_sql as sql
import t4panel_db_account_fence as fence
import t4panel_db_account_fence_journal as journal

spec = importlib.util.spec_from_file_location('backup_fixture', Path(__file__).with_name('test-backup-mariadb.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
BOT, PEER = '8863203143', '8973044179'
OPERATION = 'a' * 32


def reject(action, expected=(ValueError, RuntimeError, OSError)):
    try:
        action()
    except expected:
        return
    raise AssertionError('unsafe database account fence was accepted')


def generated(bot, marker='a'):
    return [{'purpose': purpose, 'username': 't4' + bot + suffix + marker * 12, 'password': password * 64}
            for purpose, suffix, password in (('panel', 'p', 'a'), ('runtime', 'r', 'b'))]


def spawn(root, socket, account, statements):
    config = root / ('client-' + account['username'] + '.cnf')
    config.write_text('[client]\nuser=' + account['username'] + '\npassword=' + account['password'] + '\n')
    config.chmod(0o600)
    process = subprocess.Popen(['/usr/bin/mariadb', '--defaults-file=' + str(config), '--protocol=socket',
        '--socket=' + str(socket), '--batch', '--skip-column-names', '--unbuffered'],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    process.stdin.write(statements.encode()); process.stdin.flush()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        if not selector.select(10) or process.stdout.readline() != b'ready\n':
            process.kill(); process.wait(timeout=10)
            raise RuntimeError('fixture database connection did not start')
    return process, config


def connect(config, socket):
    return subprocess.run(['/usr/bin/mariadb', '--defaults-file=' + str(config), '--protocol=socket',
        '--socket=' + str(socket), '-e', 'SELECT 1'], stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=10, check=False).returncode


def close(process):
    if process.poll() is None:
        process.kill()
        process.wait(timeout=10)
    for pipe in (process.stdin, process.stdout):
        if pipe:
            pipe.close()


def confirm():
    return None


def exercise(root, socket):
    accounts, peer = generated(BOT), generated(PEER)
    sql.command(socket, 'CREATE DATABASE bot_a; CREATE DATABASE bot_b; '
                'CREATE TABLE bot_a.items (id INT PRIMARY KEY); CREATE TABLE bot_b.items (id INT PRIMARY KEY)')
    for entry in accounts:
        sql.create(socket, 'bot_a', entry['username'], entry['password'])
    for entry in peer:
        sql.create(socket, 'bot_b', entry['username'], entry['password'])
    state = root / 'journal'; state.mkdir(mode=0o700)
    action = lambda op=OPERATION: fence.fence(BOT, op, socket, 'bot_a', accounts, state, confirm=confirm)
    check = lambda: fence.verify(BOT, OPERATION, socket, 'bot_a', accounts, state, confirm=confirm)
    reject(check)
    reject(lambda: action('invalid'))
    reject(lambda: fence.fence(PEER, OPERATION, socket, 'bot_a', accounts, state, confirm=confirm))
    reject(lambda: fence.fence(BOT, OPERATION, socket, 'bot_a', accounts, state, confirm=lambda: 1 / 0), (ZeroDivisionError,))
    assert not (state / (BOT + '.json')).exists()
    sql.command(socket, f"CREATE USER '{accounts[0]['username']}'@'%' IDENTIFIED BY 'x'")
    reject(action)
    sql.command(socket, f"DROP USER '{accounts[0]['username']}'@'%'")
    assert not (state / (BOT + '.json')).exists()
    sql.command(socket, 'GRANT SELECT ON `bot\\_a`.* TO PUBLIC')
    reject(action)
    sql.command(socket, 'REVOKE SELECT ON `bot\\_a`.* FROM PUBLIC')
    selected, selected_cfg = spawn(root, socket, accounts[0],
        "START TRANSACTION; INSERT INTO bot_a.items VALUES (7); SELECT 'ready'; SELECT SLEEP(60);\n")
    other, other_cfg = spawn(root, socket, peer[0], "SELECT 'ready'; SELECT SLEEP(60);\n")
    try:
        result = action()
        assert result == {'botId': BOT, 'operation': OPERATION, 'accountsFenced': 2,
                          'schemaFenced': False, 'safeToActivate': False}
        assert check() == result
        assert selected.wait(timeout=10) != 0
        assert other.poll() is None and connect(other_cfg, socket) == 0
        assert connect(selected_cfg, socket) != 0
        assert sql.command(socket, 'SELECT COUNT(*) FROM bot_a.items') == ['0']
        sql.command(socket, 'INSERT INTO bot_a.items VALUES (8)')
        assert sql.command(socket, 'SELECT COUNT(*) FROM bot_a.items') == ['1']
        assert action() == result
        reject(lambda: action('b' * 32))
        sql.command(socket, f"ALTER USER '{accounts[0]['username']}'@'localhost' ACCOUNT UNLOCK")
        reject(action, (RuntimeError,))
        reject(check, (RuntimeError,))
        assert other.poll() is None and connect(other_cfg, socket) == 0
    finally:
        close(selected); close(other)


def interruption(root, socket):
    accounts = generated(PEER)
    state = root / 'interrupted'; state.mkdir(mode=0o700)
    original = fence.mutation.run
    hit = []
    def interrupt(target, bot, operation, user, action):
        if action == 'kill' and user == accounts[1]['username'] and not hit:
            hit.append(True)
            raise RuntimeError('injected lost response')
        return original(target, bot, operation, user, action)
    action = lambda: fence.fence(PEER, 'c' * 32, socket, 'bot_b', accounts, state, confirm=confirm)
    with patch.object(fence.mutation, 'run', side_effect=interrupt):
        reject(action, (RuntimeError,))
    record = json.loads((state / (PEER + '.json')).read_text())
    assert record['stage'] == 'prepared' and all(fence.account_state(socket, item['username']) for item in accounts)
    reject(lambda: fence.verify(PEER, 'c' * 32, socket, 'bot_b', accounts, state, confirm=confirm), (RuntimeError,))
    killed_administrator(socket, action)
    assert action()['accountsFenced'] == 2
    assert fence.verify(PEER, 'c' * 32, socket, 'bot_b', accounts, state, confirm=confirm)['accountsFenced'] == 2
    assert json.loads((state / (PEER + '.json')).read_text())['stage'] == 'fenced'
    descriptor = journal.open_root(state)
    try:
        locked = journal.lock(descriptor, PEER)
        try:
            reject(action, (BlockingIOError,))
        finally:
            os.close(locked)
    finally:
        os.close(descriptor)


def killed_owner(root, socket):
    accounts = generated(BOT, 'b')
    sql.command(socket, 'CREATE DATABASE bot_c')
    for row in accounts:
        sql.create(socket, 'bot_c', row['username'], row['password'])
    state = root / 'killed'; state.mkdir(mode=0o700)
    action = lambda: fence.fence(BOT, 'd' * 32, socket, 'bot_c', accounts, state, confirm=confirm)
    pid = os.fork()
    if pid == 0:
        original = fence.mutation.run
        def terminate(target, bot, operation, user, phase):
            if phase == 'kill' and user == accounts[1]['username']:
                os._exit(73)
            return original(target, bot, operation, user, phase)
        fence.mutation.run = terminate
        try:
            action()
        finally:
            os._exit(74)
    _pid, status = os.waitpid(pid, 0)
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 73
    path = state / (BOT + '.json')
    assert json.loads(path.read_text())['stage'] == 'prepared'
    assert all(fence.account_state(socket, item['username']) for item in accounts)
    assert action()['accountsFenced'] == 2
    saved = path.read_bytes()
    value = json.loads(saved); value['server']['pid'] += 1
    path.write_text(json.dumps(value)); path.chmod(0o600)
    reject(action)
    path.write_bytes(saved); path.chmod(0o600)
    assert action()['accountsFenced'] == 2


def killed_administrator(socket, action):
    operation = 'c' * 32
    pid = os.fork()
    if pid == 0:
        try:
            fence.mutation._execute(socket, fence.mutation.marker(PEER, operation) + ' SELECT SLEEP(10);')
        finally:
            os._exit(0)
    try:
        until = time.monotonic() + 10
        while time.monotonic() < until and not fence.mutation.pending(socket, PEER, operation):
            time.sleep(.05)
        assert fence.mutation.pending(socket, PEER, operation) == 1
        children = Path(f'/proc/{pid}/task/{pid}/children').read_text().split()
        assert len(children) == 1
        client = int(children[0])
        reject(action, (RuntimeError,))
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0); pid = None
        until = time.monotonic() + 10
        while time.monotonic() < until:
            try:
                process = Path(f'/proc/{client}/stat').read_text().rsplit(') ', 1)[1].split()[0]
            except FileNotFoundError:
                break
            if process == 'Z':
                break
            time.sleep(.05)
        else:
            raise AssertionError('database client survived its coordinator')
        until = time.monotonic() + 15
        while time.monotonic() < until and fence.mutation.pending(socket, PEER, operation):
            time.sleep(.05)
        assert fence.mutation.pending(socket, PEER, operation) == 0
    finally:
        if pid is not None:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)


def reject_fake_server(root):
    path = root / 'not-mariadb.sock'
    with network.socket(network.AF_UNIX, network.SOCK_STREAM) as listener:
        listener.bind(str(path)); listener.listen(2)
        reject(lambda: fence.server.identity(path))
    path.unlink()


def reject_unsafe_journals(root, socket):
    parent = root / 'writable-parent'; parent.mkdir(mode=0o777); parent.chmod(0o777)
    state = parent / 'journal'; state.mkdir(mode=0o700)
    reject(lambda: fence.fence(BOT, OPERATION, socket, 'bot_a', generated(BOT), state, confirm=confirm))
    assert not list(state.iterdir())
    parent.chmod(0o700)
    link = root / 'journal-link'; link.symlink_to(state, target_is_directory=True)
    reject(lambda: fence.fence(BOT, OPERATION, socket, 'bot_a', generated(BOT), link, confirm=confirm))


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('this fixture requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-account-fence-') as name:
        root = Path(name)
        server, socket = fixture.start_server(root, 'source')
        try:
            reject_fake_server(root)
            exercise(root, socket)
            reject_unsafe_journals(root, socket)
            interruption(root, socket)
            killed_owner(root, socket)
        finally:
            fixture.stop_server(server)
    print('dedicated account locks, session drain, peer isolation and interrupted retry passed')


if __name__ == '__main__':
    main()
