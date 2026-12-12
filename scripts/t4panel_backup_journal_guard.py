#!/usr/bin/env python3
"""Pin the live agent and selected write history during a stopped-bot backup."""
from contextlib import contextmanager
import os
from pathlib import Path

from t4panel_database_registry_validate import binding as validate_binding
from t4panel_database_registry_writer import directory, read_registry
from t4panel_live_agent_identity import AgentIdentity
from t4panel_live_recovery import AgentJournal, verify_fence_root
from t4panel_mutation_fence_seal import verify as verify_seal
import t4panel_live_journal_format as wire
import t4panel_stopped_backup_set as backup_set


def held_lock(descriptor):
    info = os.fstat(descriptor)
    with open('/proc/locks', encoding='ascii') as source:
        for line in source:
            fields = line.split()
            if len(fields) < 8 or fields[1:4] != ['FLOCK', 'ADVISORY', 'WRITE'] or fields[4] != str(os.getpid()):
                continue
            device = fields[5].split(':')
            if len(device) == 3 and (int(device[0], 16), int(device[1], 16), int(device[2])) == (
                    os.major(info.st_dev), os.minor(info.st_dev), info.st_ino):
                return
    raise RuntimeError('selected bot mutation lock is not held')


class JournalGuard:
    def __init__(self, unit, expected_hash, journal, fences, owner, *, bot, zone, session_root,
                 registry, worktrees, socket):
        wire.identity(bot, zone, '0' * 32, b'0' * 32)
        self.bot, self.zone, self.path, self.owner = bot, zone, Path(journal), owner
        self.fences, self.registry, self.socket = Path(fences), Path(registry), str(socket)
        self.identity = AgentIdentity(unit, expected_hash, self.path, self.fences, owner,
            {'T4PANEL_AGENT_REVOCATION_ROOT': session_root}, zone, registry, socket, (worktrees, bot))
        self.journal = self.records = self.directory = self.fence = None
        self.verify()

    def verify_binding(self, binding):
        parent = directory(self.registry.parent, 0)
        try:
            document, _group = read_registry(parent, self.registry.name, 0)
        finally:
            os.close(parent)
        rows = [validate_binding(row) for row in document['bindings'] if row.get('botId') == self.bot]
        if len(rows) != 1 or rows[0] != binding or rows[0]['socket'] != self.socket:
            raise ValueError('journal guard database binding changed')

    def check_journal(self, journal):
        journal.check_root()
        if journal.pending() is not None:
            raise RuntimeError('a journal import is incomplete')
        if self.records is not None and journal.records(self.bot) != self.records:
            raise RuntimeError('selected write history changed during backup')

    def verify(self):
        if self.journal is None:
            with AgentJournal(self.path, self.owner, self.identity) as journal:
                self.check_journal(journal)
            return
        verify_fence_root(self.fences, self.directory)
        verify_seal(self.directory, self.bot, os.fstat(self.fence), 0)
        held_lock(self.fence)
        self.check_journal(self.journal)

    @contextmanager
    def observe(self, bot, directory, fence):
        if bot != self.bot or self.journal is not None:
            raise ValueError('invalid journal observation')
        with AgentJournal(self.path, self.owner, self.identity) as journal:
            self.journal, self.directory, self.fence = journal, directory, fence
            try:
                self.verify()
                self.records = journal.records(bot)
                self.verify()
                yield self
                self.verify()
            finally:
                self.journal = self.records = self.directory = self.fence = None

    def snapshot(self, operation, key):
        if self.journal is None or self.records is None:
            raise RuntimeError('journal observation is not active')
        self.verify()
        return wire.build(self.bot, self.zone, operation, backup_set.journal_key(key), self.records)
