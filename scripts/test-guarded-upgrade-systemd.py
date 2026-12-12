#!/usr/bin/env python3
"""Exercise the guarded switch and a failed install against a real systemd agent."""
import os
from pathlib import Path
import signal
import shutil
import sys
import tempfile

from t4panel_guarded_agent_upgrade import recover, switch
import test_guarded_upgrade_fixture as rollout
import test_live_journal_import_fixture as fixture


def crash_recovery(root, base, old, new, dropin):
    stages = ('record:prepared', 'stopped:record:staged', 'record:stopped', 'policy:opened',
              'dropin:published', 'pin:staged', 'link:staged', 'install',
              'configured:record:staged', 'record:configured', 'reload', 'start-candidate', 'record:verified')
    phases = ('prepared', 'prepared', 'stopped', 'stopped', 'stopped', 'stopped', 'stopped', 'stopped',
              'stopped', 'configured', 'configured', 'configured', 'verified')
    for index, (stage, phase) in enumerate(zip(stages, phases)):
        interrupted = rollout.driver(root, base, old, new, dropin, f'operation-{index}', kill_at=stage)
        before = interrupted.observe()
        child = os.fork()
        if child == 0:
            switch(interrupted)
            os._exit(2)
        _, status = os.waitpid(child, 0)
        assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL
        assert interrupted.recovery_phase() == phase
        interrupted.host.kill_at = None
        result = recover(interrupted)
        if phase == 'verified':
            assert result == {'recovered': False, 'active': 'candidate'}
            with interrupted.hold():
                interrupted.stop()
                with interrupted.offline():
                    interrupted.restore()
                interrupted.reload()
                interrupted.start_baseline()
                interrupted.confirm_baseline()
        else:
            assert result == {'recovered': True, 'active': 'baseline'}
        assert interrupted.observe() == before
        fixture.LIVE.peer_write(base, '7' * 31 + format(index, 'x'))


def run(baseline, candidate):
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and two agent artifacts')
    with tempfile.TemporaryDirectory(prefix='t4-guarded-upgrade-') as name:
        root = Path(name)
        binary, _digest = fixture.setup(root, candidate)
        old, new = root / 'baseline', root / 'candidate'
        old.mkdir(mode=0o755); new.mkdir(mode=0o755)
        old.chmod(0o755); new.chmod(0o755)
        for source, target in ((baseline, old / 't4panel-agent'), (candidate, new / 't4panel-agent')):
            shutil.copyfile(source, target); target.chmod(0o755)
        if rollout.digest(old / 't4panel-agent') == rollout.digest(new / 't4panel-agent'):
            with (old / 't4panel-agent').open('ab') as output:
                output.write(b'\0')
        binary.unlink()
        (root / 'policy' / 'compatible.json').unlink()
        current = root / 'current'; current.symlink_to(old, target_is_directory=True)
        pin = root / 'pin'
        pin.write_text(f'{rollout.digest(old / "t4panel-agent")}  {current}/t4panel-agent\n'); pin.chmod(0o644)
        dropin_dir = Path('/etc/systemd/system/t4panel-agent.service.d')
        if os.path.lexists(dropin_dir):
            raise RuntimeError('refusing to replace existing agent drop-ins')
        dropin_dir.mkdir(mode=0o755)
        dropin = dropin_dir / 'journal-guard-fixture.conf'
        try:
            database, socket, _client = fixture.TRACKED.fixture.start_database(root)
            try:
                pin_check = f'ExecStartPre=/usr/bin/sha256sum --status --strict --check {pin}\n'
                with fixture.agent(root, current / 't4panel-agent', socket, guarded=False, hardened=True,
                                   extra_service=pin_check) as (base, _pid):
                    fixture.LIVE.peer_write(base, 'a' * 32)
                    driver = rollout.driver(root, base, old, new, dropin, 'operation-failure', fail_install=True)
                    try:
                        switch(driver)
                    except RuntimeError as error:
                        assert str(error) == 'injected install failure'
                    else:
                        raise AssertionError('failed install was accepted')
                    assert driver.host.events[-1] == 'baseline_restored'
                    fixture.LIVE.peer_write(base, 'b' * 32)
                    crash_recovery(root, base, old, new, dropin)
                    driver = rollout.driver(root, base, old, new, dropin, 'operation-success')
                    assert switch(driver) == {'checked': True, 'activated': True}
                    assert driver.host.events[-1] == 'verified'
                    fixture.LIVE.peer_write(base, 'c' * 32)
            finally:
                database.terminate()
                database.wait(timeout=15)
        finally:
            shutil.rmtree(dropin_dir)
            fixture.FIXTURE.command('daemon-reload', check=False)
    print('systemd upgrade restored a failed install and activated the guarded candidate')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: test-guarded-upgrade-systemd.py BASELINE CANDIDATE')
    run(*(Path(path).resolve(strict=True) for path in sys.argv[1:]))
