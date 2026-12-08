#!/usr/bin/env python3
"""Observe processes of the one static test pilot without stopping anything."""
import json
import os
from pathlib import Path
import pwd
import resource
import subprocess
import sys
import tempfile

from t4panel_live_agent_identity import process_start

BOT = '8863203143'
USER = 't4pilot886320'
UNITS = {'php': 't4panel-8863203143-php.service', 'webhook': 't4panel-8863203143-webhook.service',
         'cron': 't4panel-8863203143-cron.service'}


def unit_state(unit):
    result = subprocess.run(['/usr/bin/systemctl', 'show', unit, '--property=ActiveState', '--property=MainPID',
                             '--property=ControlGroup', '--property=InvocationID'], capture_output=True,
                            text=True, timeout=5, check=True, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    fields = {}
    for line in result.stdout.splitlines():
        key, value = line.split('=', 1)
        if key in fields:
            raise RuntimeError('duplicate unit state')
        fields[key] = value
    if (set(fields) != {'ActiveState', 'MainPID', 'ControlGroup', 'InvocationID'}
            or fields['ActiveState'] not in ('active', 'inactive', 'failed', 'activating', 'deactivating', 'reloading')
            or not fields['MainPID'].isdigit()):
        raise RuntimeError('invalid test-pilot unit state')
    group = fields['ControlGroup']
    if group and (not group.startswith('/') or '//' in group or any(part in ('.', '..') for part in group.split('/'))):
        raise RuntimeError('invalid unit cgroup')
    return fields


def pids(uid):
    def limit():
        resource.setrlimit(resource.RLIMIT_FSIZE, (65536, 65536))
    with tempfile.TemporaryFile() as output:
        result = subprocess.run(['/usr/bin/pgrep', '--euid', str(uid)], stdout=output, stderr=subprocess.DEVNULL,
                                timeout=5, check=False, preexec_fn=limit, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
        if result.returncode not in (0, 1) or output.tell() >= 65536:
            raise RuntimeError('test-pilot processes cannot be enumerated')
        output.seek(0)
        rows = output.read().splitlines()
    if len(rows) > 1024 or any(not row.isdigit() or int(row) < 2 for row in rows):
        raise RuntimeError('invalid test-pilot process list')
    return sorted({int(row) for row in rows})


def identity(pid, uid):
    started = process_start(pid)
    status = Path(f'/proc/{pid}/status').read_bytes()
    if len(status) > 65536:
        raise RuntimeError('invalid process status')
    lines = [line.split()[1:] for line in status.splitlines() if line.startswith(b'Uid:')]
    if len(lines) != 1 or len(lines[0]) != 4 or int(lines[0][1]) != uid:
        raise RuntimeError('test-pilot process identity changed')
    groups = Path(f'/proc/{pid}/cgroup').read_bytes()
    if len(groups) > 4096:
        raise RuntimeError('invalid process cgroup')
    unified = [line[3:].decode('ascii') for line in groups.splitlines() if line.startswith(b'0::')]
    if len(unified) != 1 or not unified[0].startswith('/') or process_start(pid) != started:
        raise RuntimeError('test-pilot process changed')
    return started, unified[0]


def snapshot(uid):
    units = {name: unit_state(unit) for name, unit in UNITS.items()}
    processes = {pid: identity(pid, uid) for pid in pids(uid)}
    if pids(uid) != list(processes) or units != {name: unit_state(unit) for name, unit in UNITS.items()}:
        raise RuntimeError('test-pilot process observation changed')
    return units, processes


def observe():
    if os.geteuid() != 0:
        raise PermissionError('test-pilot observation requires root')
    uid = pwd.getpwnam(USER).pw_uid
    if uid <= 0:
        raise ValueError('test-pilot identity must be unprivileged')
    units, processes = snapshot(uid)
    if (units, processes) != snapshot(uid):
        raise RuntimeError('test-pilot process observation changed')
    counts = {name: 0 for name in UNITS}
    unclassified = 0
    for _pid, (_started, cgroup) in processes.items():
        matches = [name for name, fields in units.items() if fields['ControlGroup']
                   and (cgroup == fields['ControlGroup'] or cgroup.startswith(fields['ControlGroup'] + '/'))]
        if len(matches) > 1:
            raise RuntimeError('ambiguous test-pilot cgroup')
        if matches:
            counts[matches[0]] += 1
        else:
            unclassified += 1
    return {'botId': BOT, 'totalProcesses': len(processes), 'processesByService': counts,
            'unclassifiedProcesses': unclassified,
            'serviceStates': {name: fields['ActiveState'] for name, fields in units.items()},
            'pointInTimeOnly': True, 'runtimeChanged': False}


def main():
    if len(sys.argv) != 1:
        return 2
    try:
        print(json.dumps(observe(), separators=(',', ':')))
        return 0
    except Exception:
        print('test-pilot process observation failed', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
