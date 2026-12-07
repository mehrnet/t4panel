#!/usr/bin/env python3
"""Synthetic Git wrapper that fails if the service leaks privileges to Git."""
import os
from pathlib import Path
import socket
import sys


def fields():
    return dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)


def check():
    status = fields()
    assert os.geteuid() != 0 and os.getegid() != 0 and not os.getgroups()
    assert all(int(status[name].strip(), 16) == 0 for name in ('CapEff', 'CapPrm', 'CapAmb'))
    assert status['NoNewPrivs'].strip() == '1'
    try:
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        pass
    else:
        raise AssertionError('Git child can create an Internet socket')
    try:
        Path('/t4panel/8973044179/secret').read_text()
    except PermissionError:
        pass
    else:
        raise AssertionError('Git child can read another bot')


if __name__ == '__main__':
    check()
    os.execv('/usr/bin/git', ['/usr/bin/git', *sys.argv[1:]])
