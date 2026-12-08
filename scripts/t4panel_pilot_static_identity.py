#!/usr/bin/env python3
"""Pin the known static test-pilot agent and its single database binding."""
import json
import os
from pathlib import Path
import stat

from t4panel_database_registry_validate import binding as validate_binding
from t4panel_live_agent_identity import executable, process_start, unit_state
from t4panel_webhook_config import unique_fields

BOT = '8863203143'
UNIT = 't8panel-agent.service'


def static_binding(pid):
    with open(f'/proc/{pid}/environ', 'rb') as source:
        raw = source.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise ValueError('agent environment is too large')
    environment = {}
    for item in raw.split(b'\0'):
        if b'=' not in item:
            continue
        key, value = item.split(b'=', 1)
        if key in environment:
            raise ValueError('duplicate agent environment')
        environment[key] = value
    unsupported = (b'T4PANEL_AGENT_DATABASE_REGISTRY', b'T4PANEL_AGENT_ACCESS_GATE_ROOT',
                   b'T4PANEL_AGENT_ACCESS_EPOCH_ROOT')
    if any(key in environment for key in unsupported):
        raise ValueError('agent does not use the verified static pilot configuration')
    mapping = json.loads(environment[b'T4PANEL_AGENT_DATABASES'], object_pairs_hook=unique_fields)
    if not isinstance(mapping, dict) or set(mapping) != {BOT}:
        raise ValueError('agent does not have exactly the pilot binding')
    row = mapping[BOT]
    if not isinstance(row, list) or len(row) != 4:
        raise ValueError('invalid pilot binding')
    value = {'botId': BOT, 'socket': row[0], 'database': row[1], 'username': row[2],
             'password': row[3], 'writable': False}
    return validate_binding(value)


class StaticPilot:
    def __init__(self, expected):
        if os.geteuid() != 0:
            raise PermissionError('static pilot inspection requires root')
        self.pid, self.invocation = unit_state(UNIT)
        self.started = process_start(self.pid)
        self.executable = executable(self.pid, expected)
        self.owner = os.stat(f'/proc/{self.pid}').st_uid
        if self.owner == 0:
            raise ValueError('pilot agent must be unprivileged')
        self.binding = static_binding(self.pid)
        self.verify()

    def verify(self):
        if unit_state(UNIT) != (self.pid, self.invocation) or process_start(self.pid) != self.started:
            raise RuntimeError('pilot agent changed')
        if os.stat(f'/proc/{self.pid}').st_uid != self.owner:
            raise RuntimeError('pilot agent identity changed')
        info = os.stat(f'/proc/{self.pid}/exe')
        stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if stamp != self.executable or static_binding(self.pid) != self.binding:
            raise RuntimeError('pilot agent configuration changed')
        command = Path(f'/proc/{self.pid}/cmdline').read_bytes().rstrip(b'\0').split(b'\0')
        if len(command) != 2 or command[1] != b'serve':
            raise RuntimeError('pilot agent is not serving')
        path = self.binding['socket']
        host, process = os.stat(path), os.stat(f'/proc/{self.pid}/root' + path)
        if (not stat.S_ISSOCK(host.st_mode)
                or (host.st_dev, host.st_ino) != (process.st_dev, process.st_ino)):
            raise RuntimeError('pilot database socket differs from the host')
        if unit_state(UNIT) != (self.pid, self.invocation) or process_start(self.pid) != self.started:
            raise RuntimeError('pilot agent changed')
