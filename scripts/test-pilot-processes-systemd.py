#!/usr/bin/env python3
"""Exercise the test-pilot process observation on disposable systemd units."""
import json
import os
import pwd
import signal
import subprocess
import sys
import time
from unittest import mock

import t4panel_pilot_processes as INVENTORY


def command(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=15)


def require_empty_runner():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    try:
        pwd.getpwnam(INVENTORY.USER)
        raise RuntimeError('refusing to replace an existing user')
    except KeyError:
        pass
    for unit in INVENTORY.UNITS.values():
        result = subprocess.run(['systemctl', 'show', unit, '--property=LoadState', '--value'],
                                capture_output=True, text=True, timeout=5)
        if result.returncode == 0 and result.stdout.strip() != 'not-found':
            raise RuntimeError('refusing to replace an existing service')


def start(unit):
    command('systemd-run', '--unit=' + unit.removesuffix('.service'), '--property=User=' + INVENTORY.USER,
            '--property=Type=exec', '/usr/bin/sleep', '120')


def call():
    result = command(sys.executable, INVENTORY.__file__)
    assert not result.stderr
    return json.loads(result.stdout)


def wait_counts(total, unknown):
    for _ in range(50):
        try:
            result = call()
            if result['totalProcesses'] == total and result['unclassifiedProcesses'] == unknown:
                return result
        except subprocess.CalledProcessError:
            pass
        time.sleep(.1)
    raise AssertionError('test-pilot process counts did not settle')


def exercise():
    php, webhook = INVENTORY.UNITS['php'], INVENTORY.UNITS['webhook']
    start(php)
    start(webhook)
    result = wait_counts(2, 0)
    assert result['processesByService'] == {'php': 1, 'webhook': 1, 'cron': 0}
    assert result['pointInTimeOnly'] and not result['runtimeChanged']
    assert all(key not in result for key in ('pid', 'paths', 'commands'))
    other = subprocess.Popen(['/usr/sbin/runuser', '-u', INVENTORY.USER, '--', '/usr/bin/sleep', '120'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        assert wait_counts(3, 1)['processesByService'] == {'php': 1, 'webhook': 1, 'cron': 0}
    finally:
        os.killpg(other.pid, signal.SIGTERM)
        other.wait(timeout=10)
    wait_counts(2, 0)
    command('systemctl', 'stop', webhook)
    result = wait_counts(1, 0)
    assert result['serviceStates']['webhook'] == 'inactive' and result['processesByService']['php'] == 1
    with mock.patch.object(INVENTORY, 'snapshot', side_effect=[({}, {}), ({'changed': {}}, {})]):
        try:
            INVENTORY.observe()
            raise AssertionError('unstable process observation accepted')
        except RuntimeError:
            pass
    invalid = subprocess.run([sys.executable, INVENTORY.__file__, 'other-bot'], capture_output=True, text=True)
    assert invalid.returncode != 0 and not invalid.stdout


def main():
    require_empty_runner()
    try:
        command('useradd', '--system', '--no-create-home', '--user-group', INVENTORY.USER)
        exercise()
    finally:
        for unit in INVENTORY.UNITS.values():
            subprocess.run(['systemctl', 'stop', unit], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(['systemctl', 'reset-failed', unit], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(['userdel', INVENTORY.USER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print('test-pilot process inventory, orphan detection, unit changes and unstable snapshot denial passed')


if __name__ == '__main__':
    main()
