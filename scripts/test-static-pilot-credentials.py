#!/usr/bin/env python3
"""Rehearse static-pilot credential preparation on disposable services."""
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


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PREP = load('static_pilot_prep', 'prepare-static-pilot-database-account.py')
TRACKED = load('static_pilot_tracked', 'test-tracked-write-http.py')
CONFIG = load('static_pilot_config', 't4panel_pilot_php_config.py')
BOT = '8863203143'
UNIT = 't8panel-agent.service'


def reject(function, error):
    try:
        function()
    except error:
        return
    raise AssertionError('unsafe static pilot request was accepted')


def write_config(tree, content):
    path = tree / 'config.php'
    path.write_text(content)
    path.chmod(0o660)
    os.chown(path, TRACKED.AGENT.pw_uid, TRACKED.AGENT.pw_gid)


def config_fixture(tree, marker):
    return ("<?php\n// $dbhost = 'ignored';\n$dbhost = 'localhost';\n$dbname = 'fence_test';\n"
            "$usernamedb = 'fixture';\n$passworddb = 'fixture';\n"
            f"file_put_contents('{marker}', 'must-not-execute');\n")


def config_checks(trees, tree, marker):
    original = config_fixture(tree, marker)
    write_config(tree, original)
    fields = CONFIG.inspect(trees, TRACKED.AGENT.pw_uid)['fields']
    assert fields['$dbhost']['value'] == 'localhost' and fields['$dbname']['value'] == 'fence_test'
    assert 'value' not in fields['$passworddb'] and 'value' not in fields['$usernamedb']
    assert not marker.exists()
    for changed in (original + "\n$dbhost = 'localhost';\n",
                    original.replace("$dbhost = 'localhost';", "if (true) { $dbhost = 'localhost'; }"),
                    original.replace("$dbhost = 'localhost';", "if (true) $dbhost = 'localhost';"),
                    original.replace("$dbname = 'fence_test';", "$dbname = getenv('DB');")):
        write_config(tree, changed)
        reject(lambda: CONFIG.inspect(trees, TRACKED.AGENT.pw_uid), ValueError)
    write_config(tree, original)
    config = tree / 'config.php'
    hardlink = tree / 'other.php'
    os.link(config, hardlink)
    reject(lambda: CONFIG.inspect(trees, TRACKED.AGENT.pw_uid), ValueError)
    hardlink.unlink()
    config.rename(tree / 'real.php')
    config.symlink_to('real.php')
    reject(lambda: CONFIG.inspect(trees, TRACKED.AGENT.pw_uid), OSError)
    config.unlink()
    (tree / 'real.php').rename(config)
    return original


def start_service(binary, socket_path):
    existing = subprocess.run(['systemctl', 'show', UNIT, '--property=LoadState', '--value'],
                              capture_output=True, text=True, timeout=5)
    if existing.returncode == 0 and existing.stdout.strip() != 'not-found':
        raise RuntimeError('refusing to replace an existing agent service')
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
    env = {'T4PANEL_AGENT_LISTEN': f'127.0.0.1:{port}', 'T4PANEL_AGENT_TOKEN': TRACKED.TOKEN,
           'T4PANEL_AGENT_ZONE': TRACKED.ZONE, 'T4PANEL_AGENT_GRANT_KEY': TRACKED.KEY.hex(),
           'T4PANEL_AGENT_DATABASES': json.dumps({BOT: [str(socket_path), 'fence_test', 'fence', 'fixture']},
                                               separators=(',', ':'))}
    args = ['systemd-run', '--unit=t8panel-agent', '--property=User=nobody', '--property=Type=exec']
    args += ['--setenv=' + key + '=' + value for key, value in env.items()]
    subprocess.run(args + [str(binary), 'serve'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f'http://127.0.0.1:{port}'
    for _ in range(100):
        try:
            code, _body = TRACKED.worktrees.call(base, 'GET', '/v1/capabilities', TRACKED.TOKEN)
            if code == 200:
                return base
        except OSError:
            pass
        time.sleep(.1)
    raise RuntimeError('disposable static agent did not become ready')


def request(base):
    code, body = TRACKED.worktrees.call(base, 'GET', f'/v1/database/{BOT}', TRACKED.grant(BOT))
    TRACKED.worktrees.expect(code, 200, body)


def wait_request(base):
    for _ in range(100):
        try:
            request(base)
            return
        except (OSError, AssertionError):
            time.sleep(.1)
    raise RuntimeError('restarted synthetic agent did not become ready')


def interrupted_config(digest, trees, tree, root):
    vault = root / 'changed-config-vault'
    vault.mkdir(mode=0o700)
    original = PREP.ACCOUNT.sql.verify
    def modify(*args):
        original(*args)
        with (tree / 'config.php').open('a') as target:
            target.write('\n// changed during preparation\n')
    PREP.ACCOUNT.sql.verify = modify
    try:
        reject(lambda: PREP.prepare(digest, trees=trees, vault=vault), ValueError)
        assert (vault / f'{BOT}.runtime.json').is_file()
        assert not (vault / f'{BOT}.runtime.ready').exists()
    finally:
        PREP.ACCOUNT.sql.verify = original


def changed_during_check(digest, trees, tree, original):
    validate_socket = PREP.ACCOUNT.database_socket
    def modify(binding):
        result = validate_socket(binding)
        with (tree / 'config.php').open('a') as target:
            target.write('\n// changed during inspection\n')
        return result
    PREP.ACCOUNT.database_socket = modify
    try:
        reject(lambda: PREP.check(digest, trees=trees), ValueError)
    finally:
        PREP.ACCOUNT.database_socket = validate_socket
        write_config(tree, original)


def interrupted_agent(digest, trees, root):
    vault = root / 'restarted-agent-vault'
    vault.mkdir(mode=0o700)
    original = PREP.ACCOUNT.sql.verify
    def restart(*args):
        original(*args)
        subprocess.run(['systemctl', 'restart', UNIT], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    PREP.ACCOUNT.sql.verify = restart
    try:
        reject(lambda: PREP.prepare(digest, trees=trees, vault=vault), RuntimeError)
        assert (vault / f'{BOT}.runtime.json').is_file()
        assert not (vault / f'{BOT}.runtime.ready').exists()
    finally:
        PREP.ACCOUNT.sql.verify = original


def reject_wrong_config(digest, trees, tree, root, original):
    vault = root / 'wrong-config-vault'
    for modified in (original.replace("$dbhost = 'localhost';", "$dbhost = '127.0.0.1';"),
                     original.replace("$dbname = 'fence_test';", "$dbname = 'peer_test';")):
        write_config(tree, modified)
        reject(lambda: PREP.prepare(digest, trees=trees, vault=vault), ValueError)
        reject(lambda: PREP.check(digest, trees=trees), ValueError)
        assert not vault.exists()
    write_config(tree, original)


def command_preflight(digest, root, socket_path):
    trees = Path('/t4panel')
    vault = Path('/var/lib/t4panel-database-credentials')
    if os.path.lexists(trees) or os.path.lexists(vault):
        raise RuntimeError('refusing to replace an existing pilot tree or credential vault')
    trees.mkdir(mode=0o755)
    try:
        before_users = PREP.ACCOUNT.sql.command(socket_path, 'SELECT COUNT(*) FROM mysql.user')
        tree = trees / BOT
        tree.mkdir(mode=0o770)
        write_config(tree, config_fixture(tree, root / 'cli-unexpected-execution'))
        command = [sys.executable, str(Path(__file__).with_name('prepare-static-pilot-database-account.py')),
                   '--check', digest]
        response = subprocess.run(command, capture_output=True, text=True, timeout=15, check=True)
        assert json.loads(response.stdout) == {'botId': BOT, 'staticPilot': True,
                                                'databaseMatched': True, 'runtimeChanged': False}
        assert not response.stderr and not (root / 'cli-unexpected-execution').exists()
        failed = subprocess.run(command[:-1] + ['0' * 64], capture_output=True, text=True, timeout=15)
        assert failed.returncode != 0 and not failed.stdout
        assert not vault.exists()
        assert PREP.ACCOUNT.sql.command(socket_path, 'SELECT COUNT(*) FROM mysql.user') == before_users
        prepare = command[:2] + ['--purpose', 'panel', digest]
        created = subprocess.run(prepare, capture_output=True, text=True, timeout=30, check=True)
        assert json.loads(created.stdout) == {'botId': BOT, 'purpose': 'panel', 'created': True,
                                              'attached': False, 'staticPilot': True, 'runtimeChanged': False}
        assert not created.stderr and (vault / f'{BOT}.panel.ready').is_file()
        assert PREP.ACCOUNT.sql.command(socket_path, 'SELECT COUNT(*) FROM mysql.user') == [str(int(before_users[0]) + 1)]
    finally:
        shutil.rmtree(trees)
        if vault.exists():
            shutil.rmtree(vault)


def exercise(root, binary, socket_path):
    trees, vault = root / 'trees', root / 'vault'
    trees.mkdir(mode=0o755)
    vault.mkdir(mode=0o700)
    tree = trees / BOT
    tree.mkdir(mode=0o770)
    marker = root / 'unexpected-execution'
    original = config_checks(trees, tree, marker)
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    base = start_service(binary, socket_path)
    try:
        pid = PREP.StaticPilot(digest).pid
        reject(lambda: PREP.prepare('0' * 64, trees=trees, vault=vault), RuntimeError)
        reject(lambda: PREP.prepare(digest, purpose='invalid', trees=trees, vault=vault), ValueError)
        reject_wrong_config(digest, trees, tree, root, original)
        before_users = PREP.ACCOUNT.sql.command(socket_path, 'SELECT COUNT(*) FROM mysql.user')
        assert PREP.check(digest, trees=trees) == {'botId': BOT, 'staticPilot': True,
                                                   'databaseMatched': True, 'runtimeChanged': False}
        assert not list(vault.iterdir())
        assert PREP.ACCOUNT.sql.command(socket_path, 'SELECT COUNT(*) FROM mysql.user') == before_users
        command_preflight(digest, root, socket_path)
        changed_during_check(digest, trees, tree, original)
        request(base)
        result = PREP.prepare(digest, trees=trees, vault=vault)
        assert result == {'botId': BOT, 'purpose': 'runtime', 'created': True, 'attached': False,
                          'staticPilot': True, 'runtimeChanged': False}
        assert (vault / f'{BOT}.runtime.ready').is_file() and not marker.exists()
        panel = PREP.prepare(digest, purpose='panel', trees=trees, vault=vault)
        assert panel == {'botId': BOT, 'purpose': 'panel', 'created': True, 'attached': False,
                         'staticPilot': True, 'runtimeChanged': False}
        runtime_entry = json.loads((vault / f'{BOT}.runtime.json').read_bytes())
        panel_entry = json.loads((vault / f'{BOT}.panel.json').read_bytes())
        assert runtime_entry['username'] != panel_entry['username']
        assert runtime_entry['password'] != panel_entry['password']
        assert (vault / f'{BOT}.panel.ready').is_file()
        assert PREP.StaticPilot(digest).pid == pid
        request(base)
        interrupted_config(digest, trees, tree, root)
        write_config(tree, original)
        request(base)
        assert PREP.StaticPilot(digest).pid == pid
        interrupted_agent(digest, trees, root)
        assert PREP.StaticPilot(digest).pid != pid
        wait_request(base)
        PREP.ACCOUNT.sql.command(socket_path, 'DROP DATABASE fence_test')
        reject(lambda: PREP.check(digest, trees=trees), ValueError)
    finally:
        subprocess.run(['systemctl', 'stop', UNIT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(['systemctl', 'reset-failed', UNIT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 2:
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4panel-static-pilot-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        database, socket_path, _client = TRACKED.fixture.start_database(root)
        try:
            exercise(root, binary, socket_path)
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('static pilot preparation, PHP tokenization, changed-config rejection and unchanged agent passed')


if __name__ == '__main__':
    main()
