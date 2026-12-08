#!/usr/bin/env python3
"""Observe pinned unit files; do not authorize an unattested drop-in profile."""
import os
from pathlib import Path
import stat


OBSERVED_SERVICE = 'a6476f928883d37af1291478d3c8cd3968e02a78923ceef44545fb06ded30376'
OBSERVED_DROPINS = (
    ('timeout.conf', 'd10d8feb46700e0bd447207639c23f542b1282c787f808a837135d7e3afc07b7'),
    ('worktree-write.conf', '4b524295ae51d4d560720c914732aa7b9d9fe03463577cff52539e931e0a1eb4'),
)


def protected_directory(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
            or os.path.realpath(path) != str(path)):
        raise ValueError('unsafe systemd unit directory')


def reported_unit(systemctl, unit):
    text = systemctl('show', unit, '--property=LoadState', '--property=FragmentPath',
                     '--property=DropInPaths', '--property=NeedDaemonReload')
    fields = {}
    for line in text.splitlines():
        if '=' not in line:
            raise RuntimeError('invalid systemd unit report')
        key, value = line.split('=', 1)
        if key in fields:
            raise RuntimeError('invalid systemd unit report')
        fields[key] = value
    expected = {'LoadState', 'FragmentPath', 'DropInPaths', 'NeedDaemonReload'}
    if (set(fields) != expected or fields['LoadState'] != 'loaded'
            or fields['NeedDaemonReload'] != 'no'):
        raise RuntimeError('systemd unit is not safely loaded')
    return fields


def verify_unit(root, unit, expected_hash, dropins, digest, systemctl, check_directory):
    path = root / unit
    directory = root / (unit + '.d')
    if dropins:
        check_directory(directory)
    expected_paths = tuple(sorted(str(directory / name) for name, _hash in dropins))
    for _ in range(2):
        if digest(path) != expected_hash:
            raise RuntimeError(f'legacy unit {unit} does not match the verified profile')
        report = reported_unit(systemctl, unit)
        paths = report['DropInPaths'].split()
        if (report['FragmentPath'] != str(path) or len(paths) != len(expected_paths)
                or tuple(sorted(paths)) != expected_paths):
            raise RuntimeError(f'legacy unit {unit} has unverified systemd configuration')
        for name, expected in dropins:
            if digest(directory / name) != expected:
                raise RuntimeError(f'legacy unit {unit} has an unverified drop-in')
        if dropins:
            check_directory(directory)


def observe_files(root, timer, service, timer_hash, service_hash, digest, systemctl, *,
                  observed_hash=OBSERVED_SERVICE, observed_dropins=OBSERVED_DROPINS,
                  check_directory=protected_directory):
    root = Path(root)
    check_directory(root)
    verify_unit(root, timer, timer_hash, (), digest, systemctl, check_directory)
    actual = digest(root / service)
    if actual == service_hash:
        dropins, name = (), 'candidate'
    elif actual == observed_hash:
        dropins, name = observed_dropins, 'observed'
    else:
        raise RuntimeError(f'legacy unit {service} does not match a verified profile')
    verify_unit(root, service, actual, dropins, digest, systemctl, check_directory)
    return name


def verify(root, timer, service, timer_hash, service_hash, digest, systemctl, **kwargs):
    name = observe_files(root, timer, service, timer_hash, service_hash, digest, systemctl, **kwargs)
    if name != 'candidate':
        raise RuntimeError('observed drop-in profile lacks loaded-manager attestation')
