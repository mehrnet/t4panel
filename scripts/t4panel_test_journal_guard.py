#!/usr/bin/env python3
"""Read-only checks for the two-test-bot zone's tracked-write journal."""
import json
import os
from pathlib import Path
import pwd
import stat

BOT_IDS = ('8863203143', '8973044179')
JOURNAL = Path('/var/lib/t4panel-agent/write-journal')
REGISTRY = Path('/etc/t4panel-agent/database-registry/databases.json')
TREES = Path('/t4panel')
FENCES = Path('/var/lib/t4panel-mutation-fences')
HASH = '4c9e7a9c3f277eb20162d1130c7d507e751661f28e4bfcbecf58eca38d8184ea'


def capabilities(previous, grants, available):
    keys = ('available', 'cellAvailable', 'batchAvailable', 'importAvailable', 'rowAvailable')
    for bot in BOT_IDS:
        status, body = previous.request(f'/v1/database/{bot}/writes', grants[bot])
        value = json.loads(body)
        if status != 200 or value.get('botId') != bot or any(value.get(key) is not available for key in keys):
            raise RuntimeError('tracked database capability differs from expected state')
    for bot, peer in (BOT_IDS, tuple(reversed(BOT_IDS))):
        if previous.request(f'/v1/database/{peer}/writes', grants[bot])[0] != 401:
            raise RuntimeError('tracked database capability exposed a peer')
    if previous.request(f'/v1/database/{BOT_IDS[0]}/writes')[0] != 401:
        raise RuntimeError('tracked database capability exposed an unauthenticated request')


def pristine(*, allow_missing):
    if not os.path.lexists(JOURNAL):
        if allow_missing:
            return
        raise RuntimeError('write journal is missing')
    identity = pwd.getpwnam('t4panel-agent')
    info = JOURNAL.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != identity.pw_uid or info.st_gid != identity.pw_gid
            or stat.S_IMODE(info.st_mode) != 0o700 or JOURNAL.resolve() != JOURNAL):
        raise RuntimeError('write journal directory is unsafe')
    entries = set(os.listdir(JOURNAL))
    if not entries.issubset({'.agent.lock', '.initialized'}) or (not allow_missing and len(entries) != 2):
        raise RuntimeError('write journal is not pristine')
    for name in entries:
        item = (JOURNAL / name).lstat()
        if (not stat.S_ISREG(item.st_mode) or item.st_uid != identity.pw_uid or item.st_nlink != 1
                or stat.S_IMODE(item.st_mode) != 0o600):
            raise RuntimeError('write journal metadata is unsafe')
    if '.initialized' in entries and (JOURNAL / '.initialized').read_bytes() != b't4panel-write-journal-v1\n':
        raise RuntimeError('write journal marker is invalid')


class EnabledAgent:
    def __init__(self, agent_identity, revocation_root):
        self.lock = os.open(JOURNAL / '.agent.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            owner = pwd.getpwnam('t4panel-agent').pw_uid
            self.identity = agent_identity.AgentIdentity('t4panel-agent.service', HASH, JOURNAL, FENCES, owner,
                {'T4PANEL_AGENT_REVOCATION_ROOT': revocation_root}, 'pizza-next')
            self.pid = self.identity.pid
            self.verify()
        except BaseException:
            os.close(self.lock)
            raise

    def close(self):
        os.close(self.lock)

    def verify(self):
        self.identity.verify(self.lock)
        raw = Path(f'/proc/{self.pid}/environ').read_bytes().split(b'\0')
        pairs = [item.split(b'=', 1) for item in raw if b'=' in item]
        env = dict(pairs)
        if len(pairs) != len(env):
            raise RuntimeError('agent environment has duplicate entries')
        expected = {b'T4PANEL_AGENT_DATABASE_REGISTRY': os.fsencode(REGISTRY),
                    b'T4PANEL_AGENT_WORKTREE_PARENT': os.fsencode(TREES),
                    b'T4PANEL_AGENT_DYNAMIC_WORKTREES': b'1'}
        if any(env.get(key) != value for key, value in expected.items()) or any(key in env for key in (
                b'T4PANEL_AGENT_DATABASES', b'T4PANEL_AGENT_DATABASE_EDIT_BOT',
                b'T4PANEL_AGENT_DATABASE_EDIT_BOTS', b'T4PANEL_AGENT_WORKTREES', b'T4PANEL_AGENT_PILOT_WORKTREE',
                b'T4PANEL_AGENT_ACCESS_GATE_ROOT', b'T4PANEL_AGENT_ACCESS_EPOCH_ROOT')):
            raise RuntimeError('agent database or worktree configuration changed')
        for path in (REGISTRY.parent, TREES, *(TREES / bot for bot in BOT_IDS)):
            host, agent = os.stat(path), os.stat(f'/proc/{self.pid}/root' + os.fspath(path))
            if (host.st_dev, host.st_ino) != (agent.st_dev, agent.st_ino):
                raise RuntimeError('agent namespace differs from the host')
        self.identity.verify(self.lock)
