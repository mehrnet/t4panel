#!/usr/bin/env python3
"""Confirm this process still owns an exclusive advisory lock on a pinned file."""
import os


def verify(descriptor):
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
    raise RuntimeError('required exclusive lock is not held')
