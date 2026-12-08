#!/usr/bin/env python3
"""Conservatively inspect known agent services before offline journal work."""
import subprocess

UNITS = ('t4panel-agent.service', 't8panel-agent.service')


def systemctl(unit):
    result = subprocess.run(['/usr/bin/systemctl', 'show', unit, '--property=LoadState', '--property=ActiveState'],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LANG': 'C.UTF-8'},
                            timeout=5, check=False, text=True)
    if result.returncode:
        raise RuntimeError('cannot inspect known agent service')
    return result.stdout


def require_stopped(query=systemctl):
    for unit in UNITS:
        fields = {}
        for line in query(unit).splitlines():
            if '=' not in line:
                raise RuntimeError('invalid agent service report')
            key, value = line.split('=', 1)
            if key in fields:
                raise RuntimeError('invalid agent service report')
            fields[key] = value
        if (set(fields) != {'LoadState', 'ActiveState'}
                or fields['LoadState'] not in ('loaded', 'not-found')
                or fields['ActiveState'] not in ('inactive', 'failed')):
            raise RuntimeError('known agent service is active or cannot be verified')
