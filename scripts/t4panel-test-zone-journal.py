#!/usr/bin/env python3
"""Enable tracked writes on the dedicated two-test-bot zone only."""
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import stat
import sys

import t4panel_journal_rollout as rollout
import t4panel_test_journal_guard as guard

ROOT = Path('/root/t4panel-artifacts/journal-enable-428c1e4')
DROPIN = Path('/etc/systemd/system/t4panel-agent.service.d/write-journal.conf')
RECORD = ROOT / 'rollout.json'
RELEASE = '/opt/t4panel-agent/releases/428c1e4'
SCHEDULER = '6f5256d661efd01c661654195b5f3dca6ebfb5675385f8209b43831f4266cbda'
FILES = {
    'provision-write-journal.py': 'd455228bb30d5985d2017ba7bbec23c39f00a6ef9a940cc716dc1ed596acf9b7',
    't4panel-agent-write-journal.conf.example': '7022204a168a1000e2205fd575ab815d9ab2933f2225ea280e5eac8206e7fd8d',
    't4panel_live_agent_identity.py': '815499feda708afa88f8b994a83642380b9dcf28eea333273b2df2b5e8a154f9',
    't4panel_session_transfer_capability.py': 'fb4b30666e9c70f7ecc56de660090c57901fd61e97d8825f76ecf24b79febd0b',
    't4panel_journal_rollout.py': 'f2e196d3105e3cda41efde03bcfe2a5fe030806c519030ad67069114e85de953',
}
PREVIOUS = {
    '/root/t4panel-artifacts/session-revocation-198c126/t4panel-session-revocation-rollout.py':
        '87c1927290035c07cc017a9f6128e7f653b52b82674dc2b4c318bdf2f2bd4a87',
    '/root/t4panel-artifacts/f88f945/t4panel-git-upgrade-f88f945.py':
        'cd28c91fe058379cf3ee91b5e8b749a8751af97ae213f4476289b263c8257288',
}


def checked_file(path, digest):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
            or info.st_mode & 0o022 or not 0 < info.st_size <= 1024 * 1024
            or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
        raise RuntimeError('rollout component does not match its verified source')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


def cutoffs(previous):
    result = {}
    for bot in guard.BOT_IDS:
        value = (previous.STATE / (bot + '.cutoff')).read_text().split()
        if len(value) != 2 or any(not item.isascii() or not item.isdecimal() for item in value):
            raise RuntimeError('session cutoff state is invalid')
        result[bot] = tuple(map(int, value))
    return result


class Driver:
    def __init__(self):
        self.recorded = False
        self.previous = load('prior_journal_rollout', Path(next(iter(PREVIOUS))))
        self.p = self.previous.previous
        self.manager = self.p.Manager(None)
        sys.path.insert(0, str(ROOT))
        self.agent_identity = load('checked_agent_identity', ROOT / 't4panel_live_agent_identity.py')

    def check(self):
        previous, p = self.previous, self.p
        for name, digest in FILES.items():
            checked_file(ROOT / name, digest)
        for name, digest in PREVIOUS.items():
            checked_file(Path(name), digest)
        trees = {entry.name for entry in guard.TREES.iterdir() if entry.name.isascii()
                 and entry.name.isdigit() and entry.is_dir()}
        bindings = json.loads(p.REGISTRY.read_text())['bindings']
        mappings = json.loads(Path('/etc/t4panel/git-history.json').read_text())['bots']
        roster = json.loads(previous.ROSTER.read_text())['botIds']
        if (trees != set(guard.BOT_IDS) or len(bindings) != 2
                or {item['botId'] for item in bindings} != set(guard.BOT_IDS)
                or mappings != {bot: 't4b' + bot for bot in guard.BOT_IDS}
                or len(roster) != 2 or set(roster) != set(guard.BOT_IDS)):
            raise RuntimeError('zone is not limited to the approved test bots')
        if (os.readlink(p.CURRENT) != RELEASE or p.digest(Path(RELEASE) / 't4panel-agent') != guard.HASH
                or previous.process_digest('t4panel-agent.service') != guard.HASH
                or previous.process_digest('t4panel-scheduler.service') != SCHEDULER
                or previous.PIN.read_text() != guard.HASH + '  /opt/t4panel-agent/current/t4panel-agent\n'):
            raise RuntimeError('running agent or scheduler differs from the verified release')
        if not all(p.unit_active(unit) for unit in (*p.SOCKETS, *p.SERVICES)):
            raise RuntimeError('required shared service is unavailable')
        if previous.command('systemctl', 'show', '-p', 'NeedDaemonReload', '--value',
                            't4panel-agent.service').stdout.strip() != b'no':
            raise RuntimeError('agent unit has an unloaded change')
        if any(os.path.lexists(path) for path in (guard.JOURNAL, DROPIN, RECORD)):
            raise RuntimeError('existing journal state requires inspection')
        env = Path(f'/proc/{previous.main_pid("t4panel-agent.service")}/environ').read_bytes().split(b'\0')
        blocked = (b'T4PANEL_AGENT_WRITE_JOURNAL=', b'T4PANEL_AGENT_ACCESS_GATE_ROOT=',
                   b'T4PANEL_AGENT_ACCESS_EPOCH_ROOT=')
        if any(item.startswith(blocked) for item in env):
            raise RuntimeError('agent has an unsupported journal or access-gate configuration')

    @contextlib.contextmanager
    def hold(self):
        with contextlib.ExitStack() as stack:
            for bot in guard.BOT_IDS:
                stack.enter_context(self.p.control_lock(bot, root=self.manager.state_root, owner=0))
                stack.callback(os.close, self.manager._operation_lock(bot, blocking=False))
            for bot in guard.BOT_IDS:
                if self.manager._read_state(bot) != 'running' or self.manager._marker_exists(bot):
                    raise RuntimeError('test bot is not running normally')
                self.manager._check_webhook_transition(bot); self.manager._check_fpm_transaction(bot)
                self.p.assert_unfenced(self.manager, bot)
                directory, fd = self.p.open_fence(self.p.FENCES, bot)
                stack.callback(os.close, directory); stack.callback(os.close, fd)
            yield

    def observe_before(self):
        initial = self.p.guard(guard.HASH)
        self.previous.enabled(initial)
        return {'tokens': self.previous.tokens(initial), 'cutoffs': cutoffs(self.previous),
                'pids': {unit: self.previous.main_pid(unit) for unit in self.p.SERVICES}}

    def verify_before(self, before):
        current = self.p.guard(guard.HASH)
        self.previous.enabled(current); self.previous.probe(current, before['tokens'])
        guard.capabilities(self.p, before['tokens'], False)
        self.verify_shared(before)

    def verify_shared(self, before):
        after = cutoffs(self.previous)
        if any(any(a < b for a, b in zip(after[bot], before['cutoffs'][bot])) for bot in guard.BOT_IDS):
            raise RuntimeError('session state regressed')
        self.previous.verify_shared(before['pids'])

    def record(self, phase):
        value = json.dumps({'schema': 1, 'phase': phase, 'agentSha256': guard.HASH,
                            'bots': list(guard.BOT_IDS)}, sort_keys=True, separators=(',', ':')).encode() + b'\n'
        temporary = ROOT / ('.record-' + os.urandom(8).hex())
        try:
            target = temporary if self.recorded else RECORD
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'wb') as output:
                output.write(value); output.flush(); os.fsync(output.fileno())
            if self.recorded:
                os.replace(temporary, RECORD)
            self.previous.sync_directory(ROOT); self.recorded = True
        finally:
            temporary.unlink(missing_ok=True)

    def stop(self):
        self.previous.command('systemctl', 'stop', 't4panel-agent.service')

    def initialize(self):
        account = pwd.getpwnam('t4panel-agent')
        guard.JOURNAL.mkdir(mode=0o700)
        os.chown(guard.JOURNAL, account.pw_uid, account.pw_gid); os.chmod(guard.JOURNAL, 0o700)
        self.previous.sync_directory(guard.JOURNAL.parent)
        self.previous.command('/usr/bin/python3', str(ROOT / 'provision-write-journal.py'), '--fresh-offline-zone')
        guard.pristine(allow_missing=False)

    def configure(self):
        if os.path.lexists(DROPIN):
            raise RuntimeError('write-journal drop-in already exists')
        self.p.synced_copy(ROOT / 't4panel-agent-write-journal.conf.example', DROPIN, 0o644)
        self.previous.command('systemctl', 'daemon-reload')

    def start(self):
        self.previous.start_agent()
        self.previous.wait_digest('t4panel-agent.service', guard.HASH)

    def verify_enabled(self, before):
        guard.pristine(allow_missing=False)
        current = guard.EnabledAgent(self.agent_identity, self.previous.STATE)
        try:
            self.previous.enabled(current); self.previous.probe(current, before['tokens'])
            guard.capabilities(self.p, before['tokens'], True)
            self.verify_shared(before); current.verify()
        finally:
            current.close()

    def rollback_pristine(self):
        guard.pristine(allow_missing=True)
        if os.path.lexists(DROPIN):
            checked_file(DROPIN, FILES['t4panel-agent-write-journal.conf.example'])
            DROPIN.unlink(); self.previous.sync_directory(DROPIN.parent)
        self.previous.command('systemctl', 'daemon-reload')


def main():
    if os.geteuid() != 0 or sys.argv[1:] not in (['--check'], ['--apply']):
        raise ValueError('root and --check or --apply are required')
    for name, digest in FILES.items():
        checked_file(ROOT / name, digest)
    for name, digest in PREVIOUS.items():
        checked_file(Path(name), digest)
    info = ROOT.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError('unsafe rollout directory')
    sys.path.insert(0, str(ROOT))
    result = rollout.activate(Driver(), check_only=sys.argv[1] == '--check')
    print(json.dumps(result, separators=(',', ':')))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('test-zone journal rollout stopped: ' + type(error).__name__, file=sys.stderr)
        raise SystemExit(1)
