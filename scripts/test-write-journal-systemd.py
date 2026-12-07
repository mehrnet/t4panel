#!/usr/bin/env python3
"""Verify first-install fencing against real systemd on a disposable container."""
import os
from pathlib import Path
import pwd
import shutil
import subprocess

UNIT = Path('/etc/systemd/system/t4panel-agent.service')
STATE = Path('/var/lib/t4panel-agent')
HELPER = Path(__file__).with_name('provision-write-journal.py')


def command(*args):
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=20, check=False)


def main():
    if (os.geteuid() != 0 or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('container') != 'docker'):
        raise RuntimeError('only run in the disposable GitHub systemd container')
    if os.path.lexists(UNIT) or os.path.lexists(STATE):
        raise RuntimeError('refusing to overwrite an existing unit or state directory')
    agent = pwd.getpwnam('t4panel-agent')
    try:
        target = STATE / 'write-journal'
        target.mkdir(mode=0o700, parents=True)
        os.chown(target, agent.pw_uid, agent.pw_gid)
        UNIT.write_text('[Service]\nType=oneshot\nExecStart=/bin/true\nRemainAfterExit=yes\n')
        assert command('systemctl', 'daemon-reload').returncode == 0
        assert command('systemctl', 'start', 't4panel-agent.service').returncode == 0
        args = ('/usr/bin/python3', str(HELPER), '--fresh-offline-zone')
        assert command(*args).returncode != 0
        assert not list(target.iterdir())
        assert command('systemctl', 'stop', 't4panel-agent.service').returncode == 0
        result = command(*args)
        assert result.returncode == 0, result.stderr
        assert (target / '.initialized').read_bytes() == b't4panel-write-journal-v1\n'
        assert command(*args).returncode != 0
        (target / '.initialized').unlink()
        assert command(*args).returncode != 0
        assert not (target / '.initialized').exists()
    finally:
        command('systemctl', 'stop', 't4panel-agent.service')
        UNIT.unlink(missing_ok=True)
        command('systemctl', 'daemon-reload')
        shutil.rmtree(STATE, ignore_errors=True)
    print('write journal initialization respected actual systemd and refused lost state')


if __name__ == '__main__':
    main()
