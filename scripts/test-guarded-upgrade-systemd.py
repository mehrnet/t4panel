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


def crash_recovery(root, base, old, new):
    stages = ('record:prepared', 'record:stopped', 'install', 'record:configured',
              'reload', 'start-candidate', 'record:verified')
    phases = ('prepared', 'stopped', 'stopped', 'configured', 'configured', 'configured', 'verified')
    for index, (stage, phase) in enumerate(zip(stages, phases)):
        interrupted = rollout.Driver(root, base, old, new, kill_at=stage)
        before = interrupted.observe()
        child = os.fork()
        if child == 0:
            switch(interrupted)
            os._exit(2)
        _, status = os.waitpid(child, 0)
        assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL
        assert interrupted.recovery_phase() == phase
        interrupted.kill_at = None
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
        for source, target in ((baseline, old), (candidate, new), (baseline, binary)):
            shutil.copyfile(source, target)
            target.chmod(0o755)
        database, socket, _client = fixture.TRACKED.fixture.start_database(root)
        try:
            with fixture.agent(root, binary, socket, guarded=False, hardened=True) as (base, _pid):
                fixture.LIVE.peer_write(base, 'a' * 32)
                driver = rollout.Driver(root, base, old, new, fail_install=True)
                try:
                    switch(driver)
                except RuntimeError as error:
                    assert str(error) == 'injected install failure'
                else:
                    raise AssertionError('failed install was accepted')
                assert driver.events[-1] == 'baseline_restored'
                fixture.LIVE.peer_write(base, 'b' * 32)
                crash_recovery(root, base, old, new)
                assert switch(driver) == {'checked': True, 'activated': True}
                assert driver.events[-1] == 'verified'
                fixture.LIVE.peer_write(base, 'c' * 32)
        finally:
            database.terminate()
            database.wait(timeout=15)
    print('systemd upgrade restored a failed install and activated the guarded candidate')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: test-guarded-upgrade-systemd.py BASELINE CANDIDATE')
    run(*(Path(path).resolve(strict=True) for path in sys.argv[1:]))
