#!/usr/bin/env python3
"""Exercise synthetic tokenized PHP configuration changes with OPcache enabled."""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

import t4panel_pilot_opcache as OPCACHE


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RUNTIME = load('pilot_runtime_php', 'test-database-runtime-php.py')
CONFIG = load('pilot_php_config', 't4panel_pilot_php_config.py')
DB, TRACKED, FENCE, ACCOUNT = RUNTIME.DB, RUNTIME.TRACKED, RUNTIME.FENCE, RUNTIME.ACCOUNT
BOT, PEER = RUNTIME.BOT, RUNTIME.PEER


def source(entry):
    fields = {'dbhost': 'localhost', 'dbname': entry['database'], 'usernamedb': entry['username'],
              'passworddb': entry['password'], 'dbsocket': entry['socket']}
    return ('<?php\n' + ''.join(f'${key} = {json.dumps(value)};\n' for key, value in fields.items())).encode()


def install(tree, data):
    account = pwd.getpwnam('www-data')
    path = tree / '.config.new'
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.fchown(descriptor, account.pw_uid, account.pw_gid)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    path.replace(tree / 'config.php')
    stat = (tree / 'config.php').stat()
    assert stat.st_uid == account.pw_uid and stat.st_gid == account.pw_gid and stat.st_mode & 0o777 == 0o600


def render(trees, tree, entry, php):
    owner = pwd.getpwnam('www-data').pw_uid
    inspection = CONFIG.inspect(trees, owner, php=php)
    content = (tree / 'config.php').read_bytes()
    replacements = []
    for field, key in (('$usernamedb', 'username'), ('$passworddb', 'password')):
        span = inspection['fields'][field]
        replacements.append((span['start'], span['end'], json.dumps(entry[key]).encode()))
    for start, end, value in sorted(replacements, reverse=True):
        content = content[:start] + value + content[end:]
    return content


def bot_script(tree):
    (tree / 'bot.php').write_text('''<?php
ini_set('display_errors', '0');
mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT);
try {
    if (PHP_SAPI !== 'cli' && (!function_exists('opcache_get_status') || !opcache_get_status(false)['opcache_enabled'])) {
        throw new Exception();
    }
    require __DIR__ . '/config.php';
    if (PHP_SAPI !== 'cli' && !opcache_is_script_cached(__DIR__ . '/config.php')) { throw new Exception(); }
    $input = PHP_SAPI === 'cli' ? ($argv[1] ?? '') : (json_decode(file_get_contents('php://input'), true)['mode'] ?? '');
    if (!in_array($input, ['old', 'new', 'rollback'], true)) { throw new Exception(); }
    $db = new mysqli($dbhost, $usernamedb, $passworddb, $dbname, 0, $dbsocket);
    if ($db->query('SELECT CURRENT_USER()')->fetch_row()[0] !== $usernamedb . '@localhost') { throw new Exception(); }
    $statement = $db->prepare('UPDATE items SET value = ? WHERE id = 1');
    $statement->bind_param('s', $input);
    $statement->execute();
    echo 'ok';
} catch (Throwable $error) {
    if (PHP_SAPI === 'cli') { exit(1); }
    http_response_code(503);
}
''')


def invalidate(endpoint, tree, fpm, enabled):
    account = pwd.getpwnam('www-data')
    def verify():
        if fpm.poll() is not None:
            raise RuntimeError('FPM stopped')
    result = OPCACHE.invalidate(endpoint, tree / 'config.php', account.pw_uid, account.pw_gid, verify)
    assert result == {'botId': BOT, 'opcacheEnabled': enabled, 'invalidated': enabled, 'runtimeChanged': False}
    assert not list(endpoint.glob('.t4panel-opcache-*.php'))


def failure_responses(endpoint, target, account):
    for response in (b'{}', b'not-json'):
        with mock.patch.object(OPCACHE, 'call', return_value=response):
            try:
                OPCACHE.invalidate(endpoint, target, account.pw_uid, account.pw_gid, lambda: None)
                raise AssertionError('unconfirmed invalidation accepted')
            except (ValueError, RuntimeError):
                pass
        assert not list(endpoint.glob('.t4panel-opcache-*.php'))
    with mock.patch.object(OPCACHE.os, 'fchown', side_effect=PermissionError('injected')):
        try:
            OPCACHE.invalidate(endpoint, target, account.pw_uid, account.pw_gid, lambda: None)
            raise AssertionError('failed setup accepted')
        except PermissionError:
            pass
    assert not list(endpoint.glob('.t4panel-opcache-*.php'))


def failure_identity(endpoint, tree, account):
    target = tree / 'config.php'
    calls = []
    def failed_identity():
        calls.append(True)
        if len(calls) == 2:
            raise RuntimeError('injected identity change')
    try:
        OPCACHE.invalidate(endpoint, target, account.pw_uid, account.pw_gid, failed_identity)
        raise AssertionError('changed FPM identity accepted')
    except RuntimeError:
        pass
    assert not list(endpoint.glob('.t4panel-opcache-*.php'))
    link = tree / 'linked-config.php'
    link.symlink_to(target)
    try:
        try:
            OPCACHE.invalidate(endpoint, link, account.pw_uid, account.pw_gid, lambda: None)
            raise AssertionError('config symlink accepted')
        except ValueError:
            pass
    finally:
        link.unlink()


def failure_edit(endpoint, target, account):
    original = target.read_bytes()
    def change_target(_socket, _filename):
        target.write_bytes(original + b'\n')
        return b'{}'
    try:
        with mock.patch.object(OPCACHE, 'call', side_effect=change_target):
            try:
                OPCACHE.invalidate(endpoint, target, account.pw_uid, account.pw_gid, lambda: None)
                raise AssertionError('concurrent config edit accepted')
            except RuntimeError:
                pass
    finally:
        target.write_bytes(original)
    assert not list(endpoint.glob('.t4panel-opcache-*.php'))


def failure_cases(endpoint, tree):
    account, target = pwd.getpwnam('www-data'), tree / 'config.php'
    failure_responses(endpoint, target, account)
    failure_identity(endpoint, tree, account)
    failure_edit(endpoint, target, account)


def disabled_cache(root, tree, fpm_binary):
    endpoint = root / 'disabled-fpm'
    endpoint.mkdir(mode=0o755)
    fpm = RUNTIME.fpm_start(root, endpoint, fpm_binary, 'php_admin_flag[opcache.enable] = off')
    try:
        invalidate(endpoint, tree, fpm, False)
    finally:
        fpm.terminate()
        fpm.wait(timeout=10)


def setup(root):
    import grp
    locks, registry, vault = root / 'locks', root / 'registry', root / 'vault'
    vault.mkdir(mode=0o700)
    group = grp.getgrgid(TRACKED.AGENT.pw_gid).gr_name
    for bot in (BOT, PEER):
        FENCE.provision(bot, root=locks, group=group, sealed=True)
    DB.provision.provision(registry, TRACKED.AGENT.pw_gid)
    return locks, registry / 'databases.json', vault


def exercise(root, socket, path, locks, vault):
    ACCOUNT.provision(BOT, 'runtime', path=path, fences=locks, vault=vault)
    fresh = RUNTIME.ACCOUNTS.record(vault, BOT, 'runtime')
    old = DB.binding(BOT, socket)
    trees, sockets, tree, endpoint = RUNTIME.make_tree(root)
    bot_script(tree)
    original = source(old)
    install(tree, original)
    fpm_binary, cli = RUNTIME.php_paths()
    replacement = render(trees, tree, fresh, cli)
    assert replacement == source({**old, 'username': fresh['username'], 'password': fresh['password']})
    directives = ('php_admin_flag[opcache.enable] = on\n'
                  'php_admin_flag[opcache.validate_timestamps] = on\n'
                  'php_admin_value[opcache.revalidate_freq] = 0\n'
                  'php_admin_value[opcache.file_update_protection] = 0')
    fpm = RUNTIME.fpm_start(root, endpoint, fpm_binary, directives)
    try:
        failure_cases(endpoint, tree)
        RUNTIME.exercise(trees, sockets, tree, cli, 'old', True)
        install(tree, replacement)
        ACCOUNT.sql.command(socket, "REVOKE ALL PRIVILEGES ON `fence\\_test`.* FROM 'fence'@'localhost'")
        invalidate(endpoint, tree, fpm, True)
        RUNTIME.exercise(trees, sockets, tree, cli, 'new', True)
        ACCOUNT.sql.command(socket, f"REVOKE ALL PRIVILEGES ON `fence\\_test`.* FROM '{fresh['username']}'@'localhost'")
        RUNTIME.exercise(trees, sockets, tree, cli, 'new', False)
        ACCOUNT.sql.command(socket, "GRANT ALL PRIVILEGES ON `fence\\_test`.* TO 'fence'@'localhost'")
        install(tree, original)
        invalidate(endpoint, tree, fpm, True)
        RUNTIME.exercise(trees, sockets, tree, cli, 'rollback', True)
        values = ACCOUNT.sql.command(socket, 'SELECT value FROM fence_test.items; SELECT value FROM peer_test.items')
        assert values == ['rollback', 'peer']
    finally:
        fpm.terminate()
        fpm.wait(timeout=10)
    disabled_cache(root, tree, fpm_binary)


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 2:
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4panel-php-config-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        locks, path, vault = setup(root)
        database, socket, _client = TRACKED.fixture.start_database(root)
        try:
            for bot in (BOT, PEER):
                DB.update_binding(bot, None, DB.binding(bot, socket), path=path, fences=locks)
            exercise(root, socket, path, locks, vault)
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('synthetic tokenized PHP config reload and rollback passed with OPcache')


if __name__ == '__main__':
    main()
