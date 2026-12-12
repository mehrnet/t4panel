#!/usr/bin/env python3
"""Exercise the test-zone host, durable switch and recovery with a real agent."""
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from t4panel_guarded_agent_upgrade import recover, switch
from t4panel_guarded_upgrade_driver import Driver
from t4panel_guarded_upgrade_files import UpgradeFiles
from t4panel_guarded_upgrade_record import Record
import t4panel_journal_start_guard as start_guard
import t4panel_session_transfer_capability as capability
import t4panel_test_guard_upgrade_host as pilot
import test_guarded_upgrade_fixture as rollout
import test_live_journal_import_fixture as fixture
import test_test_zone_guard_fixture as host_fixture


class InterruptHost(pilot.Host):
    kill_at = None

    def interrupt(self, stage):
        if self.kill_at == stage:
            os.kill(os.getpid(), signal.SIGKILL)


def operation(root, base, old, new, dropin, module, mapping, name, kill_at=None, existing_guard=False):
    with patch.object(pilot.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=fixture.FIXTURE.WRITES.UID)):
        host = InterruptHost(module, start_guard, capability, root / 'policy' / 'compatible.json',
                             mapping=mapping, existing_guard=existing_guard)
    host.kill_at = kill_at
    files = rollout.Host(root, base, old, new, dropin).files
    if existing_guard:
        files = UpgradeFiles(files.current, files.pin, files.policy, files.dropin, old, new,
                             files.old_hash, files.new_hash, files.guard, existing_guard=True)
    records = root / name; records.mkdir(mode=0o700)
    return Driver(files, Record(records, files, fault=host.interrupt), host)


def exercise(root, base, old, new, dropin, existing_guard):
    module, mapping = host_fixture.module(root, base)
    interrupted = operation(root, base, old, new, dropin, module, mapping, 'interrupted', 'link:staged', existing_guard)
    assert switch(interrupted, check_only=True) == {'checked': True, 'activated': False}
    child = os.fork()
    if child == 0:
        switch(interrupted)
        os._exit(2)
    _, status = os.waitpid(child, 0)
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL
    interrupted.host.kill_at = None
    assert recover(interrupted) == {'recovered': True, 'active': 'baseline'}
    fixture.LIVE.peer_write(base, 'b' * 32)
    driver = operation(root, base, old, new, dropin, module, mapping, 'successful', existing_guard=existing_guard)
    assert switch(driver) == {'checked': True, 'activated': True}
    fixture.LIVE.peer_write(base, 'c' * 32)
    with driver.hold():
        driver.stop()
        with driver.offline():
            driver.restore()
        driver.reload(); driver.start_baseline(); driver.confirm_baseline()
        driver.record('baseline_restored')
    fixture.LIVE.peer_write(base, 'd' * 32)


def run(baseline, candidate, existing_guard=False):
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner and two agent artifacts')
    with tempfile.TemporaryDirectory(prefix='t4-zone-guard-') as name:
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
        (root / 'gate' / (fixture.BOT + '.denied')).unlink()
        current = root / 'current'; current.symlink_to(old, target_is_directory=True)
        pin = root / 'pin'
        pin.write_text(f'{rollout.digest(old / "t4panel-agent")}  {current}/t4panel-agent\n'); pin.chmod(0o644)
        dropin_dir = Path('/etc/systemd/system/t4panel-agent.service.d')
        if os.path.lexists(dropin_dir):
            raise RuntimeError('refusing to replace existing agent drop-ins')
        dropin_dir.mkdir(mode=0o755)
        try:
            dropin = dropin_dir / 'journal-guard-fixture.conf'
            if existing_guard:
                setup = rollout.Host(root, '', old, new, dropin).files
                existing = UpgradeFiles(setup.current, setup.pin, setup.policy, setup.dropin, old, new,
                                        setup.old_hash, setup.new_hash, setup.guard, existing_guard=True)
                existing.policy.write_bytes(existing.baseline_policy); existing.policy.chmod(0o600)
                dropin.write_bytes(existing.guard); dropin.chmod(0o644)
            database, socket, _client = fixture.TRACKED.fixture.start_database(root)
            try:
                pilot.OLD, pilot.NEW = rollout.digest(old / 't4panel-agent'), rollout.digest(new / 't4panel-agent')
                pilot.ATTESTATION = root / 'attestation'
                pin_check = f'ExecStartPre=/usr/bin/sha256sum --status --strict --check {pin}\n'
                with fixture.agent(root, current / 't4panel-agent', socket, guarded=False, hardened=True,
                                   extra_service=pin_check) as (base, _pid):
                    fixture.LIVE.peer_write(base, 'a' * 32)
                    exercise(root, base, old, new, dropin, existing_guard)
            finally:
                database.terminate(); database.wait(timeout=15)
        finally:
            shutil.rmtree(dropin_dir)
            fixture.FIXTURE.command('daemon-reload', check=False)
    print('test-zone host preserved journal and sessions across switch, interruption and rollback')


if __name__ == '__main__':
    if len(sys.argv) not in (3, 4) or (len(sys.argv) == 4 and sys.argv[3] != '--existing-guard'):
        raise SystemExit('usage: test-test-zone-guard-systemd.py BASELINE CANDIDATE [--existing-guard]')
    run(*(Path(path).resolve(strict=True) for path in sys.argv[1:3]), existing_guard=len(sys.argv) == 4)
