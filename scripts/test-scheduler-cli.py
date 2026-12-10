#!/usr/bin/env python3
"""Exercise inherited PHP CLI configuration and version selection in CI."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import t4panel_scheduler_cli as cli


REPO = Path(__file__).resolve().parents[1]
BOOTSTRAP = REPO / 'deploy/runtime/php/bootstrap.php'
BOT = '8973044179'


def rejects(action):
    try:
        action()
    except (ValueError, OSError):
        return
    raise AssertionError('unsafe CLI configuration was accepted')


def check_concurrent_creation(root, php, bootstrap):
    program = ('import sys; sys.path.insert(0,sys.argv[1]); import t4panel_scheduler_cli as c; '
               'c.prepare("8.5",sys.argv[2],sys.argv[3],root=__import__("pathlib").Path(sys.argv[4]))')
    command = [sys.executable, '-c', program, str(REPO / 'scripts'), php, str(bootstrap), str(root)]
    workers = [subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(12)]
    for worker in workers:
        stdout, stderr = worker.communicate(timeout=20)
        if worker.returncode:
            raise AssertionError('concurrent CLI setup failed: ' + stderr.decode())
        assert not stdout


def check_php_child(root, php, bootstrap):
    bot_root, runtime_root = root / 'bots', root / 'runtime'
    bot_root.mkdir()
    runtime_root.mkdir()
    tree = bot_root / BOT
    runtime = runtime_root / BOT
    tree.mkdir(mode=0o777)
    tree.chmod(0o777)
    runtime.mkdir(mode=0o777)
    runtime.chmod(0o777)
    (runtime / 'execution.lock').touch(mode=0o644)
    state = root / 'lifecycle'
    state.mkdir(mode=0o755)
    child = tree / 'child.php'
    child.write_text("<?php file_put_contents(getenv('T4_TEST_RESULT'), json_encode(["
                     "BOTSAZ_INSTANCE_DIR, BOTSAZ_RELEASE_DIR, getenv('T4PANEL_BOT_ID'), PHP_BINARY]));\n")
    parent = tree / 'parent.php'
    parent.write_text("<?php if (getenv('T4_TEST_DRAIN') === '1') touch(getenv('T4_TEST_MARKER')); "
                      "$cmd = 'php ' . escapeshellarg(getenv('T4_TEST_CHILD')) . ' 2>/dev/null'; "
                      "exec($cmd, $output, $status); echo $status;\n")
    bin_dir, scan = cli.prepare('8.5', php, bootstrap, root=root)
    result = tree / 'result.json'
    env = {'PATH': bin_dir + ':/usr/bin:/bin', 'PHP_INI_SCAN_DIR': scan,
           'T4PANEL_BOT_ID': BOT, 'T4PANEL_TENANT_ROOT': str(bot_root),
           'T4PANEL_BOT_ROOT': str(tree), 'T4PANEL_RUNTIME_ROOT': str(runtime_root),
           'T4PANEL_RUNTIME_DIR': str(runtime), 'T4PANEL_LIFECYCLE_STATE_ROOT': str(state),
           'T4_TEST_CHILD': str(child), 'T4_TEST_RESULT': str(result),
           'T4_TEST_MARKER': str(runtime / 'draining'), 'T4_TEST_DRAIN': '0'}
    command = ['/usr/sbin/runuser', '-u', 'nobody', '--', php, '-d',
               'auto_prepend_file=' + str(bootstrap), str(parent)]
    first = subprocess.run(command, env=env, capture_output=True, text=True, timeout=20)
    assert first.returncode == 0 and first.stdout == '0', first.stderr
    values = json.loads(result.read_text())
    assert values[:3] == [str(tree), str(tree), BOT]
    assert os.path.samefile(values[3], php)
    result.unlink()
    stopped = subprocess.run(command, env=dict(env, T4_TEST_DRAIN='1'),
                             capture_output=True, text=True, timeout=20)
    assert stopped.returncode == 0 and stopped.stdout == '75' and not result.exists(), stopped.stderr


def check_unsafe(root, php, bootstrap):
    rejects(lambda: cli.prepare('../bad', php, bootstrap, root=root))
    rejects(lambda: cli.prepare('8.5', '/tmp/../unsafe', bootstrap, root=root))
    bin_dir, scan = cli.prepare('8.4', php, bootstrap, root=root)
    alias, config = Path(bin_dir) / 'php', Path(scan) / '99-t4panel.ini'
    alias.unlink()
    alias.symlink_to('/usr/bin/false')
    rejects(lambda: cli.prepare('8.4', php, bootstrap, root=root))
    alias.unlink()
    alias.symlink_to(php)
    config.write_text('auto_prepend_file = /tmp/untrusted.php\n')
    rejects(lambda: cli.prepare('8.4', php, bootstrap, root=root))


def main():
    if os.geteuid() != 0:
        raise RuntimeError('the scheduler CLI test requires root in an isolated CI runner')
    binary = shutil.which('php')
    if not binary or not Path('/usr/sbin/runuser').is_file():
        raise RuntimeError('PHP CLI and runuser are required')
    with tempfile.TemporaryDirectory(prefix='t4-scheduler-cli-') as name:
        root = Path(name)
        root.chmod(0o755)
        bootstrap = root / 'bootstrap.php'
        shutil.copyfile(BOOTSTRAP, bootstrap)
        bootstrap.chmod(0o644)
        check_concurrent_creation(root, binary, bootstrap)
        check_php_child(root, binary, bootstrap)
        check_unsafe(root, binary, bootstrap)
    print('inherited PHP bootstrap, selected PHP alias, drain and concurrent provisioning passed')


if __name__ == '__main__':
    main()
