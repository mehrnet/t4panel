#!/usr/bin/env python3
"""Exercise test-bot credential preparation against disposable MariaDB."""
import fcntl
import grp
import hashlib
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


DYNAMIC = load('dynamic_db_fixture', 'test-dynamic-database-registry-http.py')
ACCOUNT = load('test_db_account', 'provision-test-database-account.py')
FENCE = load('test_db_fence', 'provision-mutation-fence.py')
TRACKED = DYNAMIC.tracked
FIRST, PEER = DYNAMIC.FIRST, DYNAMIC.PEER


def reject(function, error):
    try:
        function()
    except error:
        return
    raise AssertionError('unsafe credential request was accepted')


def record(vault, bot, purpose):
    path = vault / f'{bot}.{purpose}.json'
    data = path.read_bytes()
    receipt = json.loads((vault / f'{bot}.{purpose}.ready').read_bytes())
    assert receipt == {'schema': 1, 'credentialSha256': hashlib.sha256(data).hexdigest()}
    assert path.stat().st_mode & 0o777 == 0o600
    return json.loads(data)


def check_access(entry):
    connection = (entry['socket'], entry['database'], entry['username'], entry['password'])
    ACCOUNT.sql.verify(*connection)
    reject(lambda: ACCOUNT.sql.verify(connection[0], connection[1], connection[2], connection[3] + 'x'),
           RuntimeError)
    rows = ACCOUNT.sql.command(connection[0], f'SELECT value FROM `{connection[1]}`.items WHERE id=1;',
                               user=connection[2], password=connection[3])
    assert rows == ['initial']
    reject(lambda: ACCOUNT.sql.command(connection[0], 'SELECT * FROM peer_test.items;',
                                       user=connection[2], password=connection[3]), RuntimeError)


def exercise(base, path, locks, vault, socket, client):
    first, peer = TRACKED.grant(FIRST), TRACKED.grant(PEER)
    before = path.read_bytes()
    DYNAMIC.request(base, FIRST, first)
    DYNAMIC.request(base, PEER, peer)
    def create(bot, purpose):
        return ACCOUNT.provision(bot, purpose, path=path, fences=locks, vault=vault)
    ACCOUNT.sql.command(socket, "SET GLOBAL log_output='TABLE'; SET GLOBAL general_log=ON")
    reject(lambda: create('1', 'panel'), ValueError)
    reject(lambda: create(FIRST, 'unknown'), ValueError)
    with (locks / f'{FIRST}.lock').open('r') as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        reject(lambda: create(FIRST, 'panel'), BlockingIOError)
        DYNAMIC.request(base, PEER, peer)
    vault.chmod(0o755)
    reject(lambda: create(FIRST, 'panel'), ValueError)
    vault.chmod(0o700)
    descriptor = ACCOUNT.vault_fd(vault)
    try:
        missing = {'socket': str(socket), 'database': 'does_not_exist'}
        reject(lambda: ACCOUNT.provision_locked(FIRST, 'panel', missing, descriptor, lambda: None), ValueError)
        assert not (vault / f'{FIRST}.panel.json').exists()
    finally:
        os.close(descriptor)
    original_verify = ACCOUNT.sql.verify
    def verify_while_fenced(*args):
        DYNAMIC.save(base, FIRST, first, 'initial', 'blocked', expected=503)
        DYNAMIC.save(base, PEER, peer, 'peer', 'during-provision')
        probe = (f"SELECT CURRENT_USER() = '{args[2]}@localhost', "
                 "CURRENT_ROLE() IS NULL OR CURRENT_ROLE() = 'NONE';")
        print('fixture identity checks:', ACCOUNT.sql.command(args[0], probe, user=args[2], password=args[3]), flush=True)
        return original_verify(*args)
    ACCOUNT.sql.verify = verify_while_fenced
    try:
        assert create(FIRST, 'panel') == {'botId': FIRST, 'purpose': 'panel', 'created': True, 'attached': False}
    finally:
        ACCOUNT.sql.verify = original_verify
    panel = record(vault, FIRST, 'panel')
    check_access(panel)
    reject(lambda: create(FIRST, 'panel'), FileExistsError)
    rebind_and_rollback(base, path, locks, socket, panel, first, peer)
    stale = vault / f'{FIRST}.runtime.ready'
    stale.write_bytes(b'stale')
    reject(lambda: create(FIRST, 'runtime'), FileExistsError)
    assert not (vault / f'{FIRST}.runtime.json').exists()
    stale.unlink()
    prior = os.environ.get('MYSQL_PWD')
    os.environ['MYSQL_PWD'] = 'incorrect-inherited-password'
    try:
        create(FIRST, 'runtime')
    finally:
        if prior is None:
            os.environ.pop('MYSQL_PWD', None)
        else:
            os.environ['MYSQL_PWD'] = prior
    runtime = record(vault, FIRST, 'runtime')
    assert panel['username'] != runtime['username'] and panel['password'] != runtime['password']
    check_access(runtime)
    logged = ACCOUNT.sql.command(socket, "SELECT argument FROM mysql.general_log WHERE command_type='Query'")
    assert all(entry['password'] not in line for entry in (panel, runtime) for line in logged)
    assert path.read_bytes() == before
    DYNAMIC.request(base, FIRST, first)
    DYNAMIC.request(base, PEER, peer)
    incomplete_public_grant(create, vault, client)
    replaced_fence_rejected(create, locks, vault)
    replaced_vault_rejected(path, locks, vault.parent)
    assert path.read_bytes() == before
    DYNAMIC.request(base, FIRST, first)
    DYNAMIC.request(base, PEER, peer)


def replaced_vault_rejected(path, locks, parent):
    vault, old = parent / 'other-vault', parent / 'other-vault-held'
    vault.mkdir(mode=0o700)
    original = ACCOUNT.sql.verify
    def replace_vault(*args):
        original(*args)
        vault.rename(old)
        vault.mkdir(mode=0o700)
    ACCOUNT.sql.verify = replace_vault
    try:
        reject(lambda: ACCOUNT.provision(FIRST, 'panel', path=path, fences=locks, vault=vault), ValueError)
        assert (old / f'{FIRST}.panel.json').is_file()
        assert not (old / f'{FIRST}.panel.ready').exists()
    finally:
        ACCOUNT.sql.verify = original
        if old.exists():
            vault.rmdir()
            old.rename(vault)


def replaced_fence_rejected(create, locks, vault):
    original = ACCOUNT.sql.verify
    lock, old = locks / f'{PEER}.lock', locks / f'{PEER}.held'
    def replace_fence(*args):
        original(*args)
        lock.rename(old)
        lock.touch(mode=0o640)
        os.chown(lock, 0, TRACKED.AGENT.pw_gid)
    ACCOUNT.sql.verify = replace_fence
    try:
        reject(lambda: create(PEER, 'runtime'), ValueError)
        assert (vault / f'{PEER}.runtime.json').is_file()
        assert not (vault / f'{PEER}.runtime.ready').exists()
    finally:
        ACCOUNT.sql.verify = original
        if old.exists():
            lock.unlink()
            old.rename(lock)


def rebind_and_rollback(base, path, locks, socket, panel, first, peer):
    old = DYNAMIC.binding(FIRST, socket)
    new = {**old, 'username': panel['username'], 'password': panel['password']}
    DYNAMIC.update_binding(FIRST, old, new, path=path, fences=locks)
    ACCOUNT.sql.command(socket, "REVOKE ALL PRIVILEGES ON `fence\\_test`.* FROM 'fence'@'localhost'")
    DYNAMIC.request(base, FIRST, first)
    DYNAMIC.request(base, PEER, peer)
    ACCOUNT.sql.command(socket, "GRANT ALL PRIVILEGES ON `fence\\_test`.* TO 'fence'@'localhost'")
    DYNAMIC.update_binding(FIRST, new, old, path=path, fences=locks)
    ACCOUNT.sql.command(socket, f"REVOKE ALL PRIVILEGES ON `fence\\_test`.* FROM '{panel['username']}'@'localhost'")
    DYNAMIC.request(base, FIRST, first)
    DYNAMIC.request(base, PEER, peer)
    ACCOUNT.sql.command(socket, f"GRANT ALL PRIVILEGES ON `fence\\_test`.* TO '{panel['username']}'@'localhost'")
    check_access(panel)


def incomplete_public_grant(create, vault, client):
    subprocess.run(client + ['-e', 'GRANT SELECT ON `fence\\_test`.* TO PUBLIC'], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        reject(lambda: create(PEER, 'panel'), ValueError)
        assert (vault / f'{PEER}.panel.json').is_file()
        assert not (vault / f'{PEER}.panel.ready').exists()
    finally:
        subprocess.run(client + ['-e', 'REVOKE SELECT ON `fence\\_test`.* FROM PUBLIC'], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    reject(lambda: create(PEER, 'panel'), FileExistsError)


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 2:
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4panel-db-account-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        locks, config, vault = root / 'locks', root / 'config', root / 'vault'
        vault.mkdir(mode=0o700)
        group = grp.getgrgid(TRACKED.AGENT.pw_gid).gr_name
        for bot in (FIRST, PEER):
            FENCE.provision(bot, root=locks, group=group, sealed=True)
        DYNAMIC.provision.provision(config, TRACKED.AGENT.pw_gid)
        database, socket, client = TRACKED.fixture.start_database(root)
        path = config / 'databases.json'
        process = log = None
        try:
            for bot in (FIRST, PEER):
                DYNAMIC.update_binding(bot, None, DYNAMIC.binding(bot, socket), path=path, fences=locks)
            process, log, base = DYNAMIC.start(binary, path, locks)
            TRACKED.worktrees.wait_ready(process, base, TRACKED.TOKEN, log)
            exercise(base, path, locks, vault, socket, client)
            assert process.poll() is None
        finally:
            if process and process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            if log:
                log.close()
            database.terminate()
            database.wait(timeout=15)
    print('isolated credential preparation, partial-state safety and peer continuity passed')


if __name__ == '__main__':
    main()
