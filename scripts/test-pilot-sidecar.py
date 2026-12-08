#!/usr/bin/env python3
"""Exercise the test-bot-only sidecar against disposable systemd and MariaDB."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import select
import shutil
import subprocess
import sys
import tempfile
import time


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


TRACKED = module('tracked_fixture', 'test-tracked-write-http.py')
SIDECAR = Path(__file__).with_name('t4panel_pilot_sidecar.py')
PROBE = module('pilot_sidecar', 't4panel_pilot_sidecar.py')
UNIT = 't8panel-agent.service'
BOT = '8863203143'


def systemctl(*args, check=True):
    return subprocess.run(['systemctl', *args], check=check, capture_output=True, text=True, timeout=15)


def source_service(socket_path):
    before = systemctl('show', UNIT, '--property=LoadState', '--value', check=False)
    if before.returncode == 0 and before.stdout.strip() != 'not-found':
        raise RuntimeError('refusing to replace an existing agent service')
    binding = json.dumps({BOT: [str(socket_path), 'fence_test', 'pilot_read', 'fixture']}, separators=(',', ':'))
    created = False
    try:
        subprocess.run(['systemd-run', '--unit=t8panel-agent', '--property=User=nobody', '--property=Type=exec',
                        '--setenv=T4PANEL_AGENT_DATABASES=' + binding, '/usr/bin/sleep', '120'],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15)
        created = True
        for _ in range(50):
            if systemctl('show', UNIT, '--property=ActiveState', '--value').stdout.strip() == 'active':
                return
            time.sleep(0.1)
        raise TimeoutError('synthetic source service did not start')
    except BaseException:
        if created:
            systemctl('stop', UNIT, check=False)
            systemctl('reset-failed', UNIT, check=False)
        raise


def run(binary, revision, root):
    candidate = root / 'agent'
    shutil.copyfile(Path(binary).resolve(), candidate)
    candidate.chmod(0o755)
    digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
    try:
        PROBE.candidate(str(candidate), '0' * 64, revision, pwd.getpwnam('nobody'))
    except PROBE.PilotCheckError:
        pass
    else:
        raise AssertionError('candidate with an incorrect checksum was accepted')
    database_root = root / 'database'
    database_root.mkdir(mode=0o755)
    database, socket_path, client = TRACKED.fixture.start_database(database_root)
    try:
        subprocess.run(client + ['-e', "CREATE USER 'pilot_read'@'localhost' IDENTIFIED BY 'fixture'; "
                        "GRANT SELECT ON `fence\\_test`.* TO 'pilot_read'@'localhost'; "
                        'CREATE TABLE fence_test.z_child (id INT PRIMARY KEY, parent_id INT, '
                        'CONSTRAINT test_parent FOREIGN KEY (parent_id) REFERENCES fence_test.items(id))'],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        source_service(socket_path)
        try:
            result = subprocess.run([sys.executable, str(SIDECAR), str(candidate), digest, revision],
                                    capture_output=True, text=True, timeout=30, check=True)
            report = json.loads(result.stdout)
            assert report['botId'] == BOT and report['temporary'] and all(report['checks'].values())
            assert 'fixture' not in result.stdout and 'fixture' not in result.stderr
        finally:
            systemctl('stop', UNIT, check=False)
            systemctl('reset-failed', UNIT, check=False)
    finally:
        database.terminate()
        database.wait(timeout=15)


def reject_live_fences():
    env = {'T4PANEL_AGENT_ACCESS_GATE_ROOT': '/nonexistent'}
    process = subprocess.Popen([sys.executable, '-c', "import time; print('ready', flush=True); time.sleep(30)"],
                               env=env, stdout=subprocess.PIPE)
    try:
        if not select.select([process.stdout], [], [], 5)[0] or process.stdout.readline() != b'ready\n':
            raise RuntimeError('synthetic fenced process did not become ready')
        try:
            PROBE.live_binding(process.pid)
        except PROBE.PilotCheckError:
            return
        raise AssertionError('a source with an access fence was accepted')
    finally:
        process.terminate()
        process.wait(timeout=5)
        process.stdout.close()


def main():
    if len(sys.argv) != 3 or os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    reject_live_fences()
    with tempfile.TemporaryDirectory(prefix='t4-sidecar-') as name:
        root = Path(name)
        root.chmod(0o755)
        run(sys.argv[1], sys.argv[2], root)
    print('pilot sidecar passed read-only agent, metadata, scope and unchanged-service checks')


if __name__ == '__main__':
    main()
