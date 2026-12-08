#!/usr/bin/env python3
"""Check both known agent service names in a disposable systemd fixture."""
import os
from pathlib import Path
import subprocess

from t4panel_write_transfer_services import UNITS, require_stopped, systemctl


def command(*args):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=15).stdout.strip()


def exercise(unit, path):
    path.write_text('[Service]\nType=simple\nExecStart=/bin/sleep infinity\n')
    path.chmod(0o644)
    command('systemctl', 'daemon-reload')
    command('systemctl', 'start', unit)
    try:
        require_stopped()
    except RuntimeError:
        pass
    else:
        raise AssertionError('active known agent service was accepted')
    command('systemctl', 'stop', unit)
    require_stopped()
    path.unlink()
    command('systemctl', 'daemon-reload')


def main():
    if (os.geteuid() != 0 or os.environ.get('GITHUB_ACTIONS') != 'true'
            or not Path('/run/systemd/system').is_dir()):
        raise RuntimeError('requires an isolated root CI systemd host')
    paths = [Path('/etc/systemd/system') / unit for unit in UNITS]
    if any(os.path.lexists(path) for path in paths):
        raise RuntimeError('refusing to overwrite an existing agent unit')
    for unit in UNITS:
        if 'LoadState=not-found' not in systemctl(unit).splitlines():
            raise RuntimeError('refusing to replace an installed agent service')
    try:
        require_stopped()
        for unit, path in zip(UNITS, paths):
            exercise(unit, path)
    finally:
        subprocess.run(['systemctl', 'stop', *UNITS], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for path in paths:
            path.unlink(missing_ok=True)
        subprocess.run(['systemctl', 'daemon-reload'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print('both known agent services block offline transfer while active')


if __name__ == '__main__':
    main()
