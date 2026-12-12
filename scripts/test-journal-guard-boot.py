#!/usr/bin/env python3
"""Exercise the startup guard with a protected service and volatile /run state."""
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

import test_live_journal_import_fixture as fixture


def ready(base):
    fixture.FIXTURE.wait_ready(int(base.rsplit(':', 1)[1]))
    pid = int(fixture.FIXTURE.command('show', fixture.FIXTURE.UNIT, '--property=MainPID', '--value').stdout)
    host, process = os.stat('/tmp'), os.stat(f'/proc/{pid}/root/tmp')
    assert (host.st_dev, host.st_ino) != (process.st_dev, process.st_ino), 'service does not use a private /tmp'


def guard_command(root, agent):
    source = Path(__file__).resolve().parent
    scripts = root / 'guard' / 'scripts'
    scripts.mkdir(mode=0o755, parents=True)
    for path in source.glob('*.py'):
        target = scripts / path.name
        shutil.copyfile(path, target)
        target.chmod(0o644)
    template = source.parent / 'deploy' / 't4panel-agent-journal-import-guard.conf.example'
    lines = [line.removeprefix('ExecStartPre=+') for line in template.read_text().splitlines()
             if line.startswith('ExecStartPre=+')]
    assert len(lines) == 1
    command = lines[0]
    replacements = {
        '/opt/t4panel-agent/journal-import-guard/scripts': str(scripts),
        '/opt/t4panel-agent/current/t4panel-agent': str(agent),
        '--agent-user t4panel-agent': '--agent-user nobody',
        '/etc/t4panel-agent/journal-import/compatible.json': str(root / 'policy' / 'compatible.json'),
        '/var/lib/t4panel-agent/write-journal': str(root / 'journal'),
        '/run/t4panel-agent-journal-guard': str(root / 'attestation'),
    }
    for old, new in replacements.items():
        assert command.count(old) == 1
        command = command.replace(old, new)
    return command


def run(binary):
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and agent artifact')
    with tempfile.TemporaryDirectory(prefix='t4-journal-guard-', dir='/run') as name:
        root = Path(name)
        agent, _digest = fixture.setup(root, binary)
        attestation = root / 'attestation'
        prestart = guard_command(root, agent)
        with fixture.agent(root, agent, root / 'absent.sock', hardened=True, private_tmp=True,
                           prestart_override=prestart) as (base, _pid):
            ready(base)
            fixture.FIXTURE.command('stop', fixture.FIXTURE.UNIT)
            shutil.rmtree(attestation)
            fixture.FIXTURE.command('start', fixture.FIXTURE.UNIT)
            ready(base)
            assert attestation.stat().st_uid == 0 and stat.S_IMODE(attestation.stat().st_mode) == 0o700
            assert (attestation / 'current.json').is_file()
            fixture.FIXTURE.command('stop', fixture.FIXTURE.UNIT)
            shutil.rmtree(attestation)
            attestation.symlink_to(root / 'policy', target_is_directory=True)
            try:
                assert fixture.FIXTURE.command('start', fixture.FIXTURE.UNIT, check=False).returncode != 0
            finally:
                attestation.unlink()
            fixture.FIXTURE.command('reset-failed', fixture.FIXTURE.UNIT, check=False)
            fixture.FIXTURE.command('start', fixture.FIXTURE.UNIT)
            ready(base)
    print('guard recreated protected volatile state and rejected a symlink under service hardening')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: test-journal-guard-boot.py AGENT_BINARY')
    run(Path(sys.argv[1]).resolve(strict=True))
