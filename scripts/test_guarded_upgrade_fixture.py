#!/usr/bin/env python3
"""Disposable systemd driver for the guarded agent-switch coordinator."""
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import signal

from t4panel_guarded_upgrade_files import UpgradeFiles
from t4panel_journal_rollback_safety import inspect
from t4panel_live_recovery import open_fence
from t4panel_scheduler_control import control_lock
from t4panel_write_transfer_io import Journal
from t4panel_write_transfer_services import require_stopped
import test_live_journal_import_fixture as fixture


def digest(path):
    with open(path, 'rb') as binary:
        return hashlib.file_digest(binary, 'sha256').hexdigest()


class Driver:
    def __init__(self, root, base, baseline, candidate, dropin, *, fail_install=False, kill_at=None):
        self.root, self.base = root, base
        self.baseline, self.candidate = baseline / 't4panel-agent', candidate / 't4panel-agent'
        self.binary = root / 'current' / 't4panel-agent'
        self.fail_install, self.kill_at, self.events = fail_install, kill_at, []
        script = Path(fixture.__file__).with_name('journal-import-start-guard.py').resolve()
        guard = (f'[Service]\nExecStartPre=+/usr/bin/python3 {script} --agent {self.binary} --agent-user nobody '
                 f'--policy {root / "policy" / "compatible.json"} --journal-root {root / "journal"} '
                 f'--attestation-root {root / "attestation"}\n').encode()
        self.files = UpgradeFiles(root / 'current', root / 'pin', root / 'policy' / 'compatible.json', dropin,
                                  baseline, candidate, digest(self.baseline), digest(self.candidate), guard)

    def interrupt(self, stage):
        if self.kill_at == stage:
            os.kill(os.getpid(), signal.SIGKILL)

    def check(self):
        assert digest(self.binary) == digest(self.baseline)
        fixture.FIXTURE.wait_ready(int(self.base.rsplit(':', 1)[1]))

    @contextmanager
    def hold(self):
        with ExitStack() as stack:
            for bot in sorted((fixture.BOT, fixture.PEER)):
                stack.enter_context(control_lock(bot, root=self.root / 'control'))
            for bot in sorted((fixture.BOT, fixture.PEER)):
                directory, lock = open_fence(self.root / 'fences', bot)
                stack.callback(os.close, directory)
                stack.callback(os.close, lock)
            yield

    def observe(self):
        return [(self.root / 'sessions' / (bot + '.cutoff')).read_bytes()
                for bot in (fixture.BOT, fixture.PEER)]

    def verify_common(self, before, binary):
        fixture.FIXTURE.wait_ready(int(self.base.rsplit(':', 1)[1]))
        pid = int(fixture.FIXTURE.command('show', fixture.FIXTURE.UNIT, '--property=MainPID', '--value').stdout)
        assert digest(f'/proc/{pid}/exe') == digest(binary)
        assert self.observe() == before
        token = fixture.TRACKED.grant(fixture.PEER)
        assert fixture.TRACKED.read(self.base, fixture.PEER, 'a' * 32, token)['status'] == 'completed'
        code, _body = fixture.TRACKED.call(self.base, 'GET', fixture.BOT, '/history', token)
        assert code == 401

    def verify_baseline(self, before): self.verify_common(before, self.baseline)
    def verify_candidate(self, before): self.verify_common(before, self.candidate)
    def record(self, phase):
        self.events.append(phase)
        temporary, target = self.root / 'upgrade.next', self.root / 'upgrade.json'
        with temporary.open('w') as output:
            json.dump({'phase': phase}, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
        directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        self.interrupt('record:' + phase)

    def check_recovery(self):
        assert self.recovery_phase() in ('prepared', 'stopped', 'configured', 'manual_recovery_required',
                                         'baseline_restored', 'verified')

    def recovery_phase(self): return json.loads((self.root / 'upgrade.json').read_text())['phase']
    def confirm_baseline(self): self.verify_common(self.observe(), self.baseline)
    def confirm_candidate(self): self.verify_common(self.observe(), self.candidate)
    def stop(self): fixture.FIXTURE.command('stop', fixture.FIXTURE.UNIT)
    def reload(self):
        fixture.FIXTURE.command('daemon-reload')
        self.interrupt('reload')

    def start_baseline(self): fixture.FIXTURE.command('start', fixture.FIXTURE.UNIT)

    def start_candidate(self):
        fixture.FIXTURE.command('start', fixture.FIXTURE.UNIT)
        self.interrupt('start-candidate')

    @contextmanager
    def offline(self):
        require_stopped()
        with Journal(self.root / 'journal', fixture.FIXTURE.WRITES.UID) as journal:
            before = inspect(journal)
            yield
            assert inspect(journal) == before

    def install(self):
        self.files.install(self.interrupt)
        self.interrupt('install')
        if self.fail_install:
            self.fail_install = False
            raise RuntimeError('injected install failure')

    def restore(self):
        self.files.restore()
