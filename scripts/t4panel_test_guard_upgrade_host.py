#!/usr/bin/env python3
"""Test-zone-only host checks for the guarded shared-agent upgrade."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import pwd
import subprocess
import time

from t4panel_journal_rollback_safety import inspect
from t4panel_live_recovery import AgentJournal
from t4panel_write_transfer_io import Journal
from t4panel_write_transfer_services import require_stopped

OLD = '4c9e7a9c3f277eb20162d1130c7d507e751661f28e4bfcbecf58eca38d8184ea'
NEW = 'bc940020155a9d271dc4483021087cf29696b9bf591d285d64357cf6d63a6075'
SCHEDULER = '6f5256d661efd01c661654195b5f3dca6ebfb5675385f8209b43831f4266cbda'
ATTESTATION = Path('/run/t4panel-agent-journal-guard')


class Host:
    def __init__(self, prior_module, start_guard, capability, policy, *, mapping=Path('/etc/t4panel/git-history.json'),
                 existing_guard=False):
        self.module, self.start_guard, self.capability = prior_module, start_guard, capability
        self.old = prior_module.Driver()
        self.prior, self.p, self.guard = self.old.previous, self.old.p, prior_module.guard
        self.policy = Path(policy)
        self.mapping = Path(mapping)
        self.existing_guard = existing_guard
        self.owner = pwd.getpwnam('t4panel-agent').pw_uid

    def scope(self, *, require_sockets=True):
        bots = self.guard.BOT_IDS
        trees = {entry.name for entry in self.guard.TREES.iterdir()
                 if entry.name.isascii() and entry.name.isdigit() and entry.is_dir()}
        bindings = json.loads(self.p.REGISTRY.read_text())['bindings']
        mappings = json.loads(self.mapping.read_text())['bots']
        roster = json.loads(self.prior.ROSTER.read_text())['botIds']
        if (trees != set(bots) or len(bindings) != len(bots)
                or {item['botId'] for item in bindings} != set(bots)
                or mappings != {bot: 't4b' + bot for bot in bots}
                or len(roster) != len(bots) or set(roster) != set(bots)):
            raise RuntimeError('zone is not limited to the approved test bots')
        if self.prior.process_digest('t4panel-scheduler.service') != SCHEDULER:
            raise RuntimeError('scheduler differs from the verified release')
        units = (*self.p.SERVICES, *(self.p.SOCKETS if require_sockets else ()))
        if not all(self.p.unit_active(unit) for unit in units):
            raise RuntimeError('a required shared service is unavailable')

    def check(self):
        self.scope()
        if self.prior.process_digest('t4panel-agent.service') != OLD:
            raise RuntimeError('baseline agent differs from the expected release')
        if self.prior.command('systemctl', 'show', '-p', 'NeedDaemonReload', '--value',
                              't4panel-agent.service').stdout.strip() != b'no':
            raise RuntimeError('agent unit has an unloaded change')

    def check_recovery(self): self.scope(require_sockets=False)
    def hold(self): return self.old.hold()
    def interrupt(self, _stage): pass
    def stop(self): self.prior.command('systemctl', 'stop', 't4panel-agent.service')
    def reload(self): self.prior.command('systemctl', 'daemon-reload')

    def start_baseline(self):
        self.prior.start_agent()
        self.prior.wait_digest('t4panel-agent.service', OLD)
        self.wait_agent(OLD)

    def start_candidate(self):
        self.prior.start_agent()
        self.prior.wait_digest('t4panel-agent.service', NEW)
        self.wait_agent(NEW)

    def wait_agent(self, expected):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                with self.agent(expected) as current:
                    current.verify()
                return
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                time.sleep(0.1)
        raise RuntimeError('agent did not become ready with the expected safeguards')

    @contextmanager
    def agent(self, expected):
        original = self.guard.HASH
        self.guard.HASH = expected
        current = None
        try:
            current = self.guard.EnabledAgent(self.old.agent_identity, self.prior.STATE)
            self.prior.enabled(current)
            if expected == NEW or self.existing_guard:
                self.capability.verify(current.pid, 'journal')
                self.start_guard.verify(current.identity.invocation, expected, self.policy, self.guard.JOURNAL,
                                        self.owner, ATTESTATION)
            yield current
        finally:
            if current is not None:
                current.close()
            self.guard.HASH = original

    def journal(self, current):
        with AgentJournal(self.guard.JOURNAL, self.owner, current.identity) as journal:
            inspect(journal)
            result = {bot: journal.records(bot) for bot in self.guard.BOT_IDS}
            current.verify()
            return result

    def snapshot(self, expected, grants=None):
        with self.agent(expected) as current:
            selected = self.prior.tokens(current) if grants is None else grants
            self.prior.probe(current, selected)
            self.guard.capabilities(self.p, selected, True)
            return {'grants': selected, 'cutoffs': self.module.cutoffs(self.prior),
                    'journal': self.journal(current),
                    'pids': {unit: self.prior.main_pid(unit) for unit in self.p.SERVICES}}

    def observe(self): return self.snapshot(OLD)

    def compare(self, before, expected):
        after = self.snapshot(expected, before['grants'])
        if after['journal'] != before['journal']:
            raise RuntimeError('journal changed during the guarded switch')
        for bot in self.guard.BOT_IDS:
            if any(a < b for a, b in zip(after['cutoffs'][bot], before['cutoffs'][bot])):
                raise RuntimeError('session state regressed during the guarded switch')
        self.prior.verify_shared(before['pids'])

    def verify_baseline(self, before): self.compare(before, OLD)
    def verify_candidate(self, before): self.compare(before, NEW)
    def confirm_baseline(self): self.snapshot(OLD)
    def confirm_candidate(self): self.snapshot(NEW)

    @contextmanager
    def offline(self):
        require_stopped()
        with Journal(self.guard.JOURNAL, self.owner) as journal:
            inspect(journal)
            before = {bot: journal.records(bot) for bot in self.guard.BOT_IDS}
            yield
            require_stopped()
            inspect(journal)
            if {bot: journal.records(bot) for bot in self.guard.BOT_IDS} != before:
                raise RuntimeError('journal changed during the guarded switch')
