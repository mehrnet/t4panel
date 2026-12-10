#!/usr/bin/env python3
"""Observe the test agent and its sealed bot mutation-fence configuration."""
import os
from pathlib import Path

from t4panel_live_agent_identity import executable, process_start, unit_state


def configured(pid, fences, registry=None):
    with Path(f'/proc/{pid}/environ').open('rb') as source:
        raw = source.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise RuntimeError('agent environment exceeds limit')
    needed = {b'T4PANEL_AGENT_MUTATION_FENCE_ROOT': os.fsencode(fences),
              b'T4PANEL_AGENT_MUTATION_FENCE_SEALS': b'1'}
    if registry is not None:
        needed[b'T4PANEL_AGENT_DATABASE_REGISTRY'] = os.fsencode(registry)
    found = {}
    for item in raw.split(b'\0'):
        if b'=' not in item:
            continue
        key, value = item.split(b'=', 1)
        if key == b'T4PANEL_AGENT_WRITE_JOURNAL':
            raise RuntimeError('tracked write journal must be captured separately')
        if registry is not None and key == b'T4PANEL_AGENT_DATABASES':
            raise RuntimeError('agent has an ambiguous database configuration')
        if key in needed:
            if key in found:
                raise RuntimeError('duplicate agent configuration')
            found[key] = value
    if found != needed:
        raise RuntimeError('agent is not configured for sealed mutation fences')
    command = Path(f'/proc/{pid}/cmdline').read_bytes().rstrip(b'\0').split(b'\0')
    if len(command) != 2 or command[1] != b'serve':
        raise RuntimeError('agent is not running its server')
    host, process = os.stat(fences), os.stat(f'/proc/{pid}/root' + os.fspath(fences))
    if (host.st_dev, host.st_ino) != (process.st_dev, process.st_ino):
        raise RuntimeError('agent mutation fence directory differs from the host')
    if registry is not None:
        parent = Path(registry).parent
        host, process = os.stat(parent), os.stat(f'/proc/{pid}/root' + os.fspath(parent))
        if (host.st_dev, host.st_ino) != (process.st_dev, process.st_ino):
            raise RuntimeError('agent database registry directory differs from the host')


class AgentGuard:
    def __init__(self, unit, expected_hash, fences, owner, *, registry=None):
        if os.geteuid() != 0 or type(owner) is not int or owner <= 0:
            raise PermissionError('agent observation requires root and an unprivileged agent')
        self.unit, self.fences, self.owner = unit, Path(fences), owner
        self.registry = Path(registry) if registry is not None else None
        if self.registry is not None and (not self.registry.is_absolute()
                or os.path.realpath(self.registry.parent) != str(self.registry.parent)):
            raise ValueError('unsafe agent database registry path')
        self.pid, self.invocation = unit_state(unit)
        self.started = process_start(self.pid)
        self.executable = executable(self.pid, expected_hash)
        self.verify()

    def verify(self):
        if unit_state(self.unit) != (self.pid, self.invocation) or process_start(self.pid) != self.started:
            raise RuntimeError('running agent changed')
        if os.stat(f'/proc/{self.pid}').st_uid != self.owner:
            raise RuntimeError('agent process identity changed')
        info = os.stat(f'/proc/{self.pid}/exe')
        stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if stamp != self.executable:
            raise RuntimeError('running agent executable changed')
        configured(self.pid, self.fences, self.registry)
        if unit_state(self.unit) != (self.pid, self.invocation) or process_start(self.pid) != self.started:
            raise RuntimeError('running agent changed')
