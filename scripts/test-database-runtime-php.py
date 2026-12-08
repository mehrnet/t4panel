#!/usr/bin/env python3
"""Rehearse a synthetic runtime credential change with PHP-FPM and PHP CLI."""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import time

from t4panel_update_fastcgi import post

SPEC = importlib.util.spec_from_file_location('accounts', Path(__file__).with_name('test-provision-test-database-account.py'))
ACCOUNTS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ACCOUNTS)
DB, TRACKED, FENCE, ACCOUNT = ACCOUNTS.DYNAMIC, ACCOUNTS.TRACKED, ACCOUNTS.FENCE, ACCOUNTS.ACCOUNT
BOT, PEER = ACCOUNTS.FIRST, ACCOUNTS.PEER


def php_paths():
    direct = shutil.which('php-fpm')
    if direct:
        fpm, cli = direct, shutil.which('php')
    else:
        binaries = sorted(Path('/usr/sbin').glob('php-fpm[0-9]*'))
        if not binaries:
            raise RuntimeError('PHP-FPM is unavailable')
        fpm = str(binaries[-1])
        cli = shutil.which('php' + Path(fpm).name.removeprefix('php-fpm'))
    if not cli or not fpm:
        raise RuntimeError('matching PHP CLI is unavailable')
    version = subprocess.check_output([cli, '-r', 'echo PHP_MAJOR_VERSION, ".", PHP_MINOR_VERSION;'], text=True)
    fpm_version = subprocess.check_output([fpm, '-v'], text=True)
    if (not re.search(r'^PHP ' + re.escape(version) + r'\.', fpm_version, re.MULTILINE)
            or (os.getenv('T4PANEL_TEST_PHP_VERSION') and os.getenv('T4PANEL_TEST_PHP_VERSION') != version)):
        raise RuntimeError('PHP-FPM and CLI versions do not match the requested version')
    return fpm, cli


def make_tree(root):
    trees, sockets = root / 'trees', root / 'sockets'
    tree = trees / BOT
    endpoint = sockets / ('t4panel-' + BOT)
    tree.mkdir(parents=True, mode=0o755)
    endpoint.mkdir(parents=True, mode=0o755)
    (tree / 'bot.php').write_text('''<?php
ini_set('display_errors', '0');
mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT);
try {
    $cfg = json_decode(file_get_contents(__DIR__ . '/db.json'), true, 512, JSON_THROW_ON_ERROR);
    $input = PHP_SAPI === 'cli' ? ($argv[1] ?? '') : (json_decode(file_get_contents('php://input'), true)['mode'] ?? '');
    if (!in_array($input, ['old', 'new', 'rollback'], true)) { throw new Exception(); }
    $db = new mysqli('localhost', $cfg['username'], $cfg['password'], $cfg['database'], 0, $cfg['socket']);
    if ($db->query('SELECT CURRENT_USER()')->fetch_row()[0] !== $cfg['username'] . '@localhost') { throw new Exception(); }
    $statement = $db->prepare('UPDATE items SET value = ? WHERE id = 1');
    $statement->bind_param('s', $input);
    $statement->execute();
    try { $db->query('SELECT * FROM peer_test.items'); throw new Exception(); }
    catch (mysqli_sql_exception $error) { if (!in_array($error->getCode(), [1044, 1142], true)) { throw $error; } }
    echo 'ok';
} catch (Throwable $error) {
    if (PHP_SAPI === 'cli') { exit(1); }
    http_response_code(503);
}
''')
    return trees, sockets, tree, endpoint


def config(tree, entry):
    account = pwd.getpwnam('www-data')
    temporary = tree / '.db.new'
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(temporary, flags, 0o600)
    os.fchown(descriptor, account.pw_uid, account.pw_gid)
    with os.fdopen(descriptor, 'w') as stream:
        json.dump({key: entry[key] for key in ('username', 'password', 'database', 'socket')}, stream)
    temporary.replace(tree / 'db.json')


def fpm_start(root, endpoint, binary, directives=''):
    config_path = root / 'fpm.conf'
    config_path.write_text(f'''[global]
daemonize = no
error_log = {root}/fpm.log
pid = {root}/fpm.pid
[fixture]
user = www-data
group = www-data
listen = {endpoint}/web.sock
listen.mode = 0660
pm = static
pm.max_children = 1
clear_env = yes
{directives}
''')
    process = subprocess.Popen([binary, '-F', '-y', str(config_path)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        if (endpoint / 'web.sock').exists():
            return process
        if process.poll() is not None:
            break
        time.sleep(.1)
    process.terminate()
    process.wait(timeout=10)
    raise RuntimeError('disposable PHP-FPM failed to start')


def exercise(trees, sockets, tree, cli, value, succeeds):
    result = subprocess.run(['/usr/sbin/runuser', '-u', 'www-data', '--', cli, str(tree / 'bot.php'), value],
                            capture_output=True, timeout=10, check=False)
    assert (result.returncode == 0) == succeeds
    if succeeds:
        assert result.stdout == b'ok'
    status = post(BOT, trees, sockets, 'bot.php', {'update_id': 42, 'mode': value}, timeout=10)
    assert status == (200 if succeeds else 503)


def run(root, binary):
    locks, registry, vault = root / 'locks', root / 'registry', root / 'vault'
    vault.mkdir(mode=0o700)
    import grp
    group = grp.getgrgid(TRACKED.AGENT.pw_gid).gr_name
    for bot in (BOT, PEER):
        FENCE.provision(bot, root=locks, group=group, sealed=True)
    DB.provision.provision(registry, TRACKED.AGENT.pw_gid)
    database, socket, client = TRACKED.fixture.start_database(root)
    path = registry / 'databases.json'
    agent = logs = fpm = None
    try:
        for bot in (BOT, PEER):
            DB.update_binding(bot, None, DB.binding(bot, socket), path=path, fences=locks)
        agent, logs, base = DB.start(binary, path, locks)
        TRACKED.worktrees.wait_ready(agent, base, TRACKED.TOKEN, logs)
        ACCOUNT.provision(BOT, 'runtime', path=path, fences=locks, vault=vault)
        runtime = ACCOUNTS.record(vault, BOT, 'runtime')
        trees, sockets, tree, endpoint = make_tree(root)
        fpm_binary, cli = php_paths()
        fpm = fpm_start(root, endpoint, fpm_binary)
        old = DB.binding(BOT, socket)
        config(tree, old)
        exercise(trees, sockets, tree, cli, 'old', True)
        ACCOUNT.sql.command(socket, "REVOKE ALL PRIVILEGES ON `fence\\_test`.* FROM 'fence'@'localhost'")
        exercise(trees, sockets, tree, cli, 'old', False)
        DB.request(base, PEER, TRACKED.grant(PEER))
        config(tree, runtime)
        exercise(trees, sockets, tree, cli, 'new', True)
        ACCOUNT.sql.command(socket, "GRANT ALL PRIVILEGES ON `fence\\_test`.* TO 'fence'@'localhost'")
        ACCOUNT.sql.command(socket, f"REVOKE ALL PRIVILEGES ON `fence\\_test`.* FROM '{runtime['username']}'@'localhost'")
        exercise(trees, sockets, tree, cli, 'new', False)
        config(tree, old)
        exercise(trees, sockets, tree, cli, 'rollback', True)
        values = subprocess.check_output(client + ['-N', '-e', 'SELECT value FROM fence_test.items; '
                                                   'SELECT value FROM peer_test.items'], text=True)
        assert values.splitlines() == ['rollback', 'peer']
        DB.request(base, BOT, TRACKED.grant(BOT))
        DB.request(base, PEER, TRACKED.grant(PEER))
    finally:
        if fpm and fpm.poll() is None:
            fpm.terminate()
            fpm.wait(timeout=10)
        if agent and agent.poll() is None:
            agent.kill()
            agent.wait(timeout=10)
        if logs:
            logs.close()
        database.terminate()
        database.wait(timeout=15)


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true' or len(sys.argv) != 2:
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4panel-db-php-') as name:
        root = Path(name)
        root.chmod(0o755)
        binary = root / 'agent'
        shutil.copyfile(Path(sys.argv[1]).resolve(), binary)
        binary.chmod(0o755)
        run(root, binary)
    print('synthetic PHP-FPM and matching CLI credential rebind, denial, rollback and peer isolation passed')


if __name__ == '__main__':
    main()
