#!/usr/bin/env python3
"""Verify exact synthetic unit profiles and reject unsafe variations."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

import t4panel_scheduler_handoff as handoff
import t4panel_scheduler_unit_profile as profile

TIMER, SERVICE = 'fixture.timer', 'fixture.service'


def digest(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_nlink != 1 or info.st_mode & 0o022):
        raise ValueError('unsafe fixture file')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def directory(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o022 or os.path.realpath(path) != str(path)):
        raise ValueError('unsafe fixture directory')


def write(path, content):
    path.write_bytes(content)
    path.chmod(0o644)
    return hashlib.sha256(content).hexdigest()


def rejected(callback):
    try:
        callback()
    except (RuntimeError, ValueError, OSError):
        return
    raise AssertionError('unsafe unit profile was accepted')


def check_profiles(root):
    timer_hash = write(root / TIMER, b'fixture timer\n')
    service_hash = write(root / SERVICE, b'candidate service\n')
    extra = root / (SERVICE + '.d')
    extra.mkdir(mode=0o755)
    dropins = (('first.conf', hashlib.sha256(b'first\n').hexdigest()),
               ('second.conf', hashlib.sha256(b'second\n').hexdigest()))
    observed_hash = hashlib.sha256(b'observed service\n').hexdigest()
    state = {'dropins': [], 'reload': 'no', 'fragment': str(root / SERVICE), 'load': 'loaded'}
    def show(action, unit, *_properties):
        assert action == 'show'
        values = {'LoadState': state['load'], 'NeedDaemonReload': state['reload'],
                  'FragmentPath': str(root / TIMER) if unit == TIMER else state['fragment'],
                  'DropInPaths': '' if unit == TIMER else ' '.join(state['dropins'])}
        return '\n'.join(f'{key}={value}' for key, value in values.items())
    def inspect():
        return profile.observe_files(root, TIMER, SERVICE, timer_hash, service_hash, digest, show,
                                     observed_hash=observed_hash, observed_dropins=dropins,
                                     check_directory=directory)
    def verify():
        return profile.verify(root, TIMER, SERVICE, timer_hash, service_hash, digest, show,
                              observed_hash=observed_hash, observed_dropins=dropins, check_directory=directory)
    assert inspect() == 'candidate'
    rejected(verify)
    write(extra / 'first.conf', b'first\n')
    write(extra / 'second.conf', b'second\n')
    write(root / SERVICE, b'observed service\n')
    state['dropins'] = [str(extra / name) for name, _ in dropins]
    assert inspect() == 'observed'
    rejected(verify)
    return inspect, verify, state, extra, dropins, service_hash


def tampering(root, inspect, verify, state, extra, dropins, service_hash):
    rejected(lambda: profile.verify_dropin_directory(extra, (('../escape.conf', 'x'),), directory))
    rejected(lambda: profile.verify_dropin_directory(extra, (dropins[0], dropins[0]), directory))
    timer_extra = root / (TIMER + '.d')
    timer_extra.mkdir(mode=0o755)
    write(timer_extra / 'unexpected.conf', b'extra\n')
    rejected(inspect)
    (timer_extra / 'unexpected.conf').unlink()
    timer_extra.rmdir()
    state['reload'] = 'yes'
    rejected(inspect)
    state['reload'] = 'no'
    state['load'] = 'not-found'
    rejected(inspect)
    state['load'] = 'loaded'
    state['fragment'] = str(root / 'other.service')
    rejected(inspect)
    state['fragment'] = str(root / SERVICE)
    paths = [str(extra / name) for name, _ in dropins]
    for bad in (paths[:1], paths + [str(extra / 'extra.conf')], paths + paths[:1]):
        state['dropins'] = bad
        rejected(inspect)
    state['dropins'] = paths
    unexpected = extra / 'extra.conf'
    write(unexpected, b'extra\n')
    rejected(inspect)
    unexpected.unlink()
    changed = extra / 'first.conf'
    write(changed, b'tampered\n')
    rejected(inspect)
    changed.unlink()
    changed.symlink_to(extra / 'second.conf')
    rejected(inspect)
    changed.unlink()
    write(changed, b'first\n')
    extra.chmod(0o777)
    rejected(inspect)
    extra.chmod(0o755)
    assert inspect() == 'observed'
    rejected(verify)
    write(root / SERVICE, b'other service\n')
    rejected(inspect)
    write(root / SERVICE, b'candidate service\n')
    assert digest(root / SERVICE) == service_hash
    state['dropins'] = []
    for name, _ in dropins:
        (extra / name).unlink()
    assert inspect() == 'candidate'
    rejected(verify)


def runner_gate_remains_required():
    handoff.verify_legacy_units = lambda: None
    handoff.runner_digest = lambda _path: 'not-the-fenced-runner'
    try:
        handoff.verify_legacy_runner()
    except RuntimeError as error:
        assert 'legacy runner does not match the verified ownership-fenced runner' in str(error)
        return
    raise AssertionError('unfenced runner was accepted')


def summary_is_non_authorizing_and_scoped():
    assert profile.PILOT_BOT == handoff.BOT
    calls = []
    def unit():
        calls.append('unit')
        return 'observed'
    def runner():
        calls.append('runner')
        return False
    result = profile.summary(profile.PILOT_BOT, unit, runner)
    assert result == {'botId': profile.PILOT_BOT, 'unitFiles': 'observed',
                      'fencedRunner': 'different', 'executionDrain': 'unknown', 'authorizesHandoff': False}
    calls.clear()
    rejected(lambda: profile.summary('8973044179', unit, runner))
    assert not calls
    def unavailable():
        raise OSError('fixture')
    result = profile.summary(profile.PILOT_BOT, unavailable, unavailable)
    assert result['unitFiles'] == result['fencedRunner'] == 'unknown'
    assert result['executionDrain'] == 'unknown' and result['authorizesHandoff'] is False


def cli_reports_missing_state():
    if os.geteuid() != 0:
        return
    if os.path.lexists(handoff.UNIT_ROOT / handoff.TIMER) or os.path.lexists(handoff.LEGACY_RUNNER):
        raise RuntimeError('refusing to inspect a non-disposable scheduler')
    command = [sys.executable, '-B', str(Path(profile.__file__)), profile.PILOT_BOT]
    result = json.loads(subprocess.check_output(command, text=True, timeout=30))
    assert result == {'botId': profile.PILOT_BOT, 'unitFiles': 'unknown',
                      'fencedRunner': 'unknown', 'executionDrain': 'unknown', 'authorizesHandoff': False}
    denied = subprocess.run(command[:-1] + ['8973044179'], capture_output=True, timeout=30)
    assert denied.returncode != 0


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='t4-unit-profile-') as name:
        root = Path(name)
        root.chmod(0o755)
        inspect, verify, state, extra, dropins, service_hash = check_profiles(root)
        tampering(root, inspect, verify, state, extra, dropins, service_hash)
    runner_gate_remains_required()
    summary_is_non_authorizing_and_scoped()
    cli_reports_missing_state()
    print('scheduler unit profiles, unsafe changes and independent runner gate passed')
