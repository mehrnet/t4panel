#!/usr/bin/env python3
"""Exercise the shared scheduler switch helper with disposable service fakes."""
import fcntl
import os
from pathlib import Path
import subprocess
import tempfile

source = Path(__file__).resolve().parent.parent / 'deploy/pizza-pilot/set-php-version-shared.sh'
with tempfile.TemporaryDirectory(prefix='t4-switch-') as directory:
    root = Path(directory)
    bins = root / 'bin'
    bins.mkdir()
    config = root / 'config'
    config.mkdir()
    (config / 'php-version.env').write_text('T4PANEL_PHP_VERSION=8.2\n')
    (config / 'php-paths.sh').write_text(f'T4PANEL_PHP_CLI={bins}/php\nT4PANEL_PHP_FPM={bins}/php\n')
    commands = {
        'id': 'echo 0',
        'php': 'exit 0',
        'runuser': 'exit 0',
        'systemctl': '''echo "$*" >> "$CALLS"
case "$*" in
  *cron.timer*|*cron.service*) [ "${LEGACY:-0}" = 1 ] && exit 0 || exit 3 ;;
  "restart t4panel-8863203143-php.service") [ "${FAIL_RESTART:-0}" = 1 ] && exit 1 || exit 0 ;;
  *) exit 0 ;;
esac''',
    }
    for name, code in commands.items():
        path = bins / name
        path.write_text('#!/bin/sh\n' + code + '\n')
        path.chmod(0o755)
    script = source.read_text().replace('/etc/t4panel-pizza-pilot', str(config))
    script = script.replace('/run/lock/t4panel-8863203143-php.lock', str(root / 'lock'))
    script = script.replace('/usr/bin/php8.2', str(bins / 'php')).replace('/usr/sbin/php-fpm8.2', str(bins / 'php'))
    script = script.replace('/opt/t4panel/php/$version/usr/bin/php$version', str(bins / 'php'))
    script = script.replace('/opt/t4panel/php/$version/usr/sbin/php-fpm$version', str(bins / 'php'))
    helper = root / 'helper.sh'
    helper.write_text(script)
    env = dict(os.environ, PATH=f'{bins}:/usr/bin:/bin', CALLS=str(root / 'calls'))
    def run(**extra):
        return subprocess.run(['/bin/sh', str(helper), '8.5'], env=dict(env, **extra), capture_output=True)
    with (root / 'lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert run().returncode == 4
        assert (config / 'php-version.env').read_text().endswith('8.2\n')
    assert run(LEGACY='1').returncode == 4
    assert (config / 'php-version.env').read_text().endswith('8.2\n')
    assert run(FAIL_RESTART='1').returncode != 0
    assert (config / 'php-version.env').read_text().endswith('8.2\n')
    assert run().returncode == 0
    assert (config / 'php-version.env').read_text().endswith('8.5\n')
    calls = (root / 'calls').read_text()
    assert 'start t4panel-8863203143-cron.timer' not in calls
    assert 'stop t4panel-8863203143-cron.timer' not in calls
print('shared scheduler PHP switch: ownership checks and rollback passed')
