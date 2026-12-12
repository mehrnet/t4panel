"""Disposable systemd driver for the journal rollout coordinator."""
from contextlib import contextmanager
import fcntl
import os
import pwd


class Driver:
    def __init__(self, upgrade, provision, base, release, environment, without, enabled, fences, capability):
        self.upgrade, self.provision, self.base, self.release = upgrade, provision, base, release
        self.environment, self.without, self.enabled, self.fences = environment, without, enabled, fences
        self.capability, self.phases, self.fail = capability, [], False

    def check(self):
        assert self.environment.read_text() == self.without

    @contextmanager
    def hold(self):
        held = []
        try:
            for bot in (self.upgrade.BOT, self.upgrade.PEER):
                fd = os.open(self.fences / (bot + '.lock'), os.O_RDONLY | os.O_NOFOLLOW)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); held.append(fd)
            yield
        finally:
            for fd in reversed(held):
                os.close(fd)

    def observe_before(self):
        return self.upgrade.session(self.upgrade.BOT)

    def verify_before(self, session):
        self.upgrade.ready(self.base, self.release); self.capability(self.base, False)
        assert self.upgrade.call(self.base, 'GET', f'/v1/read-access/{self.upgrade.BOT}/files', session)[0] == 204

    def record(self, phase):
        self.phases.append(phase)

    def stop(self):
        self.upgrade.command('systemctl', 'stop', self.upgrade.UNIT)

    def initialize(self):
        journal = self.upgrade.STATE_ROOT / 'journal'
        (journal / '.initialized').unlink(missing_ok=True)
        account = pwd.getpwnam(self.upgrade.USER)
        self.provision.initialize(journal, account.pw_uid, account.pw_gid)

    def configure(self):
        self.environment.write_text(self.enabled); self.environment.chmod(0o600)

    def start(self):
        self.upgrade.command('systemctl', 'start', self.upgrade.UNIT)

    def verify_enabled(self, session):
        self.upgrade.ready(self.base, self.release); self.capability(self.base, True)
        request = {'operationId': 'a' * 32, 'sql': 'UPDATE items SET value=1', 'confirmWrite': True}
        code, _body, _headers = self.upgrade.call(self.base, 'POST',
            f'/v1/database/{self.upgrade.BOT}/writes', session, request)
        assert code == 503
        assert not any(item.name.startswith(self.upgrade.BOT + '.') for item in
                       (self.upgrade.STATE_ROOT / 'journal').iterdir())
        if self.fail:
            raise RuntimeError('injected pre-exposure failure')

    def rollback_pristine(self):
        journal = self.upgrade.STATE_ROOT / 'journal'
        if any(item.name not in ('.initialized', '.agent.lock') for item in journal.iterdir()):
            raise RuntimeError('fixture journal has accepted operations')
        self.environment.write_text(self.without); self.environment.chmod(0o600)
