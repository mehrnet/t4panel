#!/usr/bin/env python3
"""Exercise literal runtime account binding with a disposable agent and MariaDB."""
import hashlib
import importlib.util
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
from threading import Event, Thread
from unittest.mock import patch

from t4panel_access_epoch import set_epoch
import t4panel_live_agent_identity as agent_identity
from t4panel_db_runtime_binding import tokenizer_extension
import t4panel_pilot_php_config as config
from t4panel_source_fence import prepare
import test_recovery_account_fence_support as database_fixture


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REGISTRY = load('runtime_registry_fixture', 'test-live-recovery-db-registry.py')
COORD, LIVE, FIXTURE, TRACKED, PAIR = REGISTRY.COORD, REGISTRY.LIVE, REGISTRY.FIXTURE, REGISTRY.TRACKED, REGISTRY.PAIR
BOT, PEER = COORD.BOT, COORD.PEER


def user_create():
    name = 't4b' + BOT
    try:
        pwd.getpwnam(name)
    except KeyError:
        pass
    else:
        raise RuntimeError('refusing to replace an existing runtime user')
    subprocess.run(['/usr/sbin/useradd', '--system', '--user-group', '--no-create-home', '--shell', '/usr/sbin/nologin', name],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return pwd.getpwnam(name)


def create_tree(root, user, accounts):
    parent = root / 'trees'; parent.mkdir(mode=0o755)
    tree = parent / BOT; tree.mkdir(mode=0o755)
    os.chown(tree, user.pw_uid, user.pw_gid)
    runtime = next(row for row in accounts if row['purpose'] == 'runtime')
    marker = root / 'never-execute-tenant-code'
    content = ("<?php\n$dbhost = 'localhost';\n$dbname = 'fence_test';\n"
               f"$usernamedb = '{runtime['username']}';\n$passworddb = '{runtime['password']}';\n"
               f"file_put_contents('{marker}', 'unsafe');\n")
    path = tree / 'config.php'; path.write_text(content); path.chmod(0o600)
    os.chown(path, user.pw_uid, user.pw_gid)
    return parent, tree, path, marker


def changed_during_capture(manager, root, digest, paths, account_fence, path):
    started, release, result = Event(), Event(), []
    original = LIVE.live.capture.backup.create
    saved = path.read_bytes()
    def held(*args, **kwargs):
        started.set()
        if not release.wait(45):
            raise TimeoutError('runtime config fixture was not released')
        return original(*args, **kwargs)
    def capture():
        try:
            result.append(COORD.take(manager, root, digest, paths, 'runtime-changed', account_fence=account_fence))
        except Exception as error:
            result.append(error)
    with patch.object(LIVE.live.capture.backup, 'create', side_effect=held):
        thread = Thread(target=capture, daemon=True); thread.start()
        try:
            if not started.wait(45):
                if result and isinstance(result[0], Exception):
                    raise result[0]
                raise TimeoutError('runtime capture did not start')
            path.write_bytes(saved.replace(b"$dbhost = 'localhost'", b"$dbhost = 'changed'"))
        finally:
            release.set(); thread.join(timeout=90)
            path.write_bytes(saved)
    assert not thread.is_alive() and len(result) == 1
    assert isinstance(result[0], ValueError) and 'runtime database config' in str(result[0])
    assert not (paths[3] / 'runtime-changed').exists()


def reject_preconditions(manager, root, digest, paths, account_fence, path, pid):
    unknown = {**account_fence, 'accounts': [dict(row) for row in account_fence['accounts']]}
    unknown['accounts'][1]['username'] = 'another_runtime_account'
    COORD.reject(lambda: COORD.take(manager, root, digest, paths, 'wrong-runtime', account_fence=unknown),
                 ValueError, 'runtime database config does not match')
    unsafe = root / 'unsafe-tokenizer.so'; unsafe.write_bytes(b'fixture'); unsafe.chmod(0o666)
    settings = {**account_fence['runtimeConfig'], 'tokenizer': str(unsafe)}
    LIVE.denied(lambda: COORD.take(manager, root, digest, paths, 'unsafe-tokenizer',
                                   account_fence={**account_fence, 'runtimeConfig': settings}))
    saved = path.with_name('saved-config'); path.rename(saved); path.symlink_to(saved)
    try:
        LIVE.denied(lambda: COORD.take(manager, root, digest, paths, 'symlink-config', account_fence=account_fence))
    finally:
        path.unlink(); saved.rename(path)
    actual_stat = os.stat
    agent_tree = f'/proc/{pid}/root{paths[0]}'
    def different_tree(value, *args, **kwargs):
        info = actual_stat(value, *args, **kwargs)
        if isinstance(value, (str, bytes, Path)) and os.fsdecode(value) == agent_tree:
            fields = list(info); fields[1] += 1
            return os.stat_result(fields)
        return info
    with patch.object(agent_identity.os, 'stat', side_effect=different_tree):
        COORD.reject(lambda: COORD.take(manager, root, digest, paths, 'wrong-tree', account_fence=account_fence),
                     RuntimeError, 'agent directory differs from the host')
    assert not (account_fence['journalRoot'] / (BOT + '.json')).exists()


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    user = user_create()
    try:
        with tempfile.TemporaryDirectory(prefix='t4-runtime-binding-') as name:
            root = Path(name); root.chmod(0o755)
            binary = root / 'agent'; shutil.copyfile(Path(sys.argv[1]).resolve(), binary); binary.chmod(0o755)
            digest = hashlib.sha256(binary.read_bytes()).hexdigest()
            tools = root / 'tools'; tools.mkdir(mode=0o755)
            tokenizer = tools / 'tokenizer.php'; shutil.copyfile(config.TOKENIZER, tokenizer); tokenizer.chmod(0o644)
            config.TOKENIZER = tokenizer
            FIXTURE.WRITES.journal(root / 'journal'); FIXTURE.fences(root / 'fences')
            for directory in ('gate', 'epochs', 'inbox', 'life'):
                (root / directory).mkdir(mode=0o755)
            for bot in (BOT, PEER):
                set_epoch(bot, root / 'epochs', None, 1)
            manager, _routes, _runtime, _locks = TRACKED.fixture.lifecycle.fixture(root / 'life')
            database, socket, _client = TRACKED.fixture.start_database(root)
            try:
                paths = LIVE.inputs(root, socket)
                account_fence = database_fixture.account_fixture(root, socket, BOT, registered_panel=True,
                                                                 registered_runtime=True)
                account_fence['registry'] = REGISTRY.registry_file(root, socket, account_fence['accounts'])
                parent, tree, path, marker = create_tree(root, user, account_fence['accounts'])
                paths = (tree, *paths[1:])
                account_fence['runtimeConfig'] = {'worktreeParent': parent, 'php': '/usr/bin/php'}
                extension, _stamp = tokenizer_extension(Path('/usr/bin/php').resolve(), None)
                if extension is not None:
                    account_fence['runtimeConfig']['tokenizer'] = str(extension)
                with FIXTURE.agent(root, binary, socket, access_roots=True,
                                   database_registry=account_fence['registry'], worktrees=parent) as (base, pid):
                    token = COORD.grant(BOT, 1)
                    code, body = TRACKED.submit(base, token, 'd' * 32, "UPDATE items SET value='saved' WHERE id=1")
                    TRACKED.worktrees.expect(code, 202, body)
                    assert TRACKED.await_status(base, 'd' * 32, token, 'completed')['affectedRows'] == 1
                    manager.stop(BOT, timeout=0)
                    prepare(manager, BOT, PAIR.SOURCE, PAIR.TARGET, PAIR.EPOCH, PAIR.OPERATION, PAIR.KEY,
                            root / 'gate', root / 'fences', root / 'inbox', root / 'epochs', 1)
                    reject_preconditions(manager, root, digest, paths, account_fence, path, pid)
                    result = COORD.run_capture(manager, root, base, digest, paths, 'runtime-good',
                                               account_fence=account_fence)
                    assert result['runtimeConfigMatched'] and result['panelBindingVerified']
                    assert not result['sourceComplete'] and not result['safeToActivate'] and not marker.exists()
                    changed_during_capture(manager, root, digest, paths, account_fence, path)
                    result = COORD.take(manager, root, digest, paths, 'runtime-retry', account_fence=account_fence)
                    assert result['runtimeConfigMatched'] and not marker.exists()
            finally:
                database.terminate(); database.wait(timeout=15)
    finally:
        subprocess.run(['/usr/sbin/userdel', user.pw_name], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print('runtime config binding, interruption detection and peer availability passed')


if __name__ == '__main__':
    main()
