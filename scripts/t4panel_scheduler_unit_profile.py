#!/usr/bin/env python3
"""Verify exact test-bot systemd unit profiles without changing services."""
import os
from pathlib import Path
import stat


OBSERVED_SERVICE = 'a6476f928883d37af1291478d3c8cd3968e02a78923ceef44545fb06ded30376'
OBSERVED_DROPINS = (
    ('timeout.conf', 'd10d8feb46700e0bd447207639c23f542b1282c787f808a837135d7e3afc07b7'),
    ('worktree-write.conf', '4b524295ae51d4d560720c914732aa7b9d9fe03463577cff52539e931e0a1eb4'),
)
PILOT_BOT = '8863203143'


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


def verify_dropin_directory(directory, dropins, check_directory):
    expected = {name for name, _hash in dropins}
    if (len(expected) != len(dropins)
            or any(Path(name).name != name or not name.endswith('.conf') for name in expected)):
        raise ValueError('invalid systemd drop-in profile')
    if not os.path.lexists(directory):
        if dropins:
            raise RuntimeError('required systemd drop-in directory is missing')
        return
    check_directory(directory)
    with os.scandir(directory) as entries:
        actual = {entry.name for entry in entries if entry.name.endswith('.conf')}
    if actual != expected:
        raise RuntimeError('systemd drop-in directory has unexpected files')


def verify_unit(root, unit, expected_hash, dropins, digest, systemctl, check_directory):
    path = root / unit
    directory = root / (unit + '.d')
    expected_paths = tuple(sorted(str(directory / name) for name, _hash in dropins))
    for _ in range(2):
        verify_dropin_directory(directory, dropins, check_directory)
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
        verify_dropin_directory(directory, dropins, check_directory)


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
    observe_files(root, timer, service, timer_hash, service_hash, digest, systemctl, **kwargs)
    # NeedDaemonReload is mtime-based: matching files can hide a stale loaded unit.
    # A handoff needs a coordinated way to attest the manager's loaded state.
    raise RuntimeError('loaded systemd unit profile is not attested; handoff is disabled')


def summary(bot, unit_probe, runner_probe):
    """Report scoped observations without authorizing any state change."""
    if bot != PILOT_BOT:
        raise ValueError('unsupported pilot bot')
    try:
        files = unit_probe()
        if files not in ('candidate', 'observed'):
            files = 'unknown'
    except (OSError, RuntimeError, ValueError):
        files = 'unknown'
    try:
        runner = runner_probe()
        runner = 'matching' if runner is True else 'different' if runner is False else 'unknown'
    except (OSError, RuntimeError, ValueError):
        runner = 'unknown'
    return {'botId': bot, 'unitFiles': files, 'fencedRunner': runner,
            'executionDrain': 'unknown', 'authorizesHandoff': False}


def main():
    import sys
    sys.dont_write_bytecode = True
    import argparse
    import json
    import t4panel_scheduler_handoff as handoff
    parser = argparse.ArgumentParser(description='Observe the test bot scheduler without making changes.')
    parser.add_argument('bot_id')
    args = parser.parse_args()
    if os.geteuid() != 0 or args.bot_id != PILOT_BOT:
        parser.error('requires root and the approved pilot bot ID')
    def unit_probe():
        return observe_files(handoff.UNIT_ROOT, handoff.TIMER, handoff.SERVICE,
            handoff.TIMER_SHA256, handoff.SERVICE_SHA256, handoff.runner_digest, handoff.systemctl)
    def runner_probe():
        return handoff.runner_digest(handoff.LEGACY_RUNNER) == handoff.FENCED_RUNNER_SHA256
    print(json.dumps(summary(args.bot_id, unit_probe, runner_probe), separators=(',', ':')))


if __name__ == '__main__':
    main()
