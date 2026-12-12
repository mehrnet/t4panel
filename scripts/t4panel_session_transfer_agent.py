#!/usr/bin/env python3
"""Pin a running agent that enforces bot access and session transfer fences."""
import os
from pathlib import Path

from t4panel_live_agent_identity import executable, process_start, unit_state
from t4panel_session_transfer_capability import verify as verify_capability


def configured(pid, session_root, gate_root, zone):
    expected = {b'T4PANEL_AGENT_REVOCATION_ROOT': os.fsencode(session_root),
                b'T4PANEL_AGENT_ACCESS_GATE_ROOT': os.fsencode(gate_root),
                b'T4PANEL_AGENT_ZONE': zone.encode('ascii')}
    with Path(f'/proc/{pid}/environ').open('rb') as source:
        raw = source.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise RuntimeError('agent environment exceeds limit')
    found = {}
    for item in raw.split(b'\0'):
        key, separator, value = item.partition(b'=')
        if separator and key in expected:
            if key in found:
                raise RuntimeError('duplicate agent session fence configuration')
            found[key] = value
    if found != expected:
        raise RuntimeError('agent is not configured for the session transfer fences')
    command = Path(f'/proc/{pid}/cmdline').read_bytes().rstrip(b'\0').split(b'\0')
    if len(command) != 2 or command[1] != b'serve':
        raise RuntimeError('agent is not running its server')
    for path in (session_root, gate_root):
        host, process = os.stat(path), os.stat(f'/proc/{pid}/root' + os.fspath(path))
        if (host.st_dev, host.st_ino) != (process.st_dev, process.st_ino):
            raise RuntimeError('agent session fence directory differs from the host')
    verify_capability(pid)


class SessionAgent:
    def __init__(self, unit, expected, owner, session_root, gate_root, zone):
        if os.geteuid() != 0 or type(owner) is not int or owner <= 0:
            raise PermissionError('session transfer requires root and an unprivileged agent')
        self.unit, self.owner = unit, owner
        self.zone = zone
        self.session_root, self.gate_root = Path(session_root), Path(gate_root)
        for path in (self.session_root, self.gate_root):
            if not path.is_absolute() or os.path.realpath(path) != str(path):
                raise ValueError('unsafe session transfer agent root')
        self.pid, self.invocation = unit_state(unit)
        self.started = process_start(self.pid)
        self.executable = executable(self.pid, expected)
        self.verify()

    def verify(self):
        if unit_state(self.unit) != (self.pid, self.invocation) or process_start(self.pid) != self.started:
            raise RuntimeError('running session transfer agent changed')
        if os.stat(f'/proc/{self.pid}').st_uid != self.owner:
            raise RuntimeError('unexpected session transfer agent identity')
        info = os.stat(f'/proc/{self.pid}/exe')
        stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if stamp != self.executable:
            raise RuntimeError('running session transfer executable changed')
        configured(self.pid, self.session_root, self.gate_root, self.zone)
        if unit_state(self.unit) != (self.pid, self.invocation) or process_start(self.pid) != self.started:
            raise RuntimeError('running session transfer agent changed')
