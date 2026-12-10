#!/usr/bin/env python3
"""Exercise scheduler CLI publication and recovery across abrupt exits."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import t4panel_scheduler_cli as cli


PROGRAM = '''
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import t4panel_scheduler_cli as cli
stage, version, php, bootstrap, root = sys.argv[2:]
rename = os.rename
def injected(source, target):
    if stage == 'after': rename(source, target)
    os._exit(91)
if stage == 'before-write':
    cli.os.fchmod = lambda *_args: os._exit(91)
else:
    cli.os.rename = injected
cli.prepare(version, php, bootstrap, root=Path(root))
'''


def crash(root, php, bootstrap, version, stage):
    command = [sys.executable, '-c', PROGRAM, str(Path(cli.__file__).parent), stage,
               version, php, str(bootstrap), str(root)]
    result = subprocess.run(command, capture_output=True, timeout=20, check=False)
    assert result.returncode == 91, result.stderr
    _, scan = cli.prepare(version, php, str(bootstrap), root=root)
    config = Path(scan) / '99-t4panel.ini'
    assert config.stat().st_nlink == 1
    assert config.read_text() == f'auto_prepend_file = "{bootstrap}"\n'
    assert not list(config.parent.parent.glob('.cli-ini-*'))


def rejects(action):
    try:
        action()
    except (ValueError, OSError):
        return
    raise AssertionError('unsafe hard link was accepted')


def legacy_link(root, php, bootstrap):
    _, scan = cli.prepare('8.9', php, str(bootstrap), root=root)
    config = Path(scan) / '99-t4panel.ini'
    old_temporary = config.parent.parent / ('.cli-ini-' + 'a' * 32)
    os.link(config, old_temporary)
    cli.prepare('8.9', php, str(bootstrap), root=root)
    assert config.stat().st_nlink == 1 and not old_temporary.exists()
    unknown = config.parent.parent / 'unrecognized-file'
    os.link(config, unknown)
    rejects(lambda: cli.prepare('8.9', php, str(bootstrap), root=root))
    assert unknown.exists() and config.stat().st_nlink == 2
    unknown.unlink()
    cli.prepare('8.9', php, str(bootstrap), root=root)
    os.link(config, old_temporary)
    os.link(config, unknown)
    rejects(lambda: cli.prepare('8.9', php, str(bootstrap), root=root))
    assert old_temporary.exists() and unknown.exists() and config.stat().st_nlink == 3
    old_temporary.unlink()
    unknown.unlink()
    suspicious = config.parent.parent / ('.cli-ini-' + 'b' * 32)
    suspicious.symlink_to(config)
    cli.prepare('8.9', php, str(bootstrap), root=root)
    assert suspicious.is_symlink()


def main():
    if os.geteuid() != 0:
        raise RuntimeError('the scheduler CLI crash test requires an isolated root CI runner')
    php = shutil.which('php')
    if not php:
        raise RuntimeError('PHP CLI is required')
    with tempfile.TemporaryDirectory(prefix='t4-scheduler-crash-') as name:
        root = Path(name)
        root.chmod(0o755)
        bootstrap = root / 'bootstrap.php'
        bootstrap.write_text('<?php\n')
        for version, stage in [('8.6', 'before-write'), ('8.7', 'before'), ('8.8', 'after')]:
            crash(root, php, bootstrap, version, stage)
        legacy_link(root, php, bootstrap)
    print('scheduler CLI interruption and legacy link recovery passed')


if __name__ == '__main__':
    main()
