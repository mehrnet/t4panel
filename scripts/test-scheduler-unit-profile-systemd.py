#!/usr/bin/env python3
"""Rehearse exact unit and drop-in verification on disposable systemd."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess

import t4panel_scheduler_handoff as handoff
import t4panel_scheduler_unit_profile as profile

ROOT = Path('/etc/systemd/system')
BASE = f't4panel-profile-fixture-{os.getpid()}'
TIMER, SERVICE, PEER = BASE + '.timer', BASE + '.service', BASE + '-peer.service'
DROPINS = ROOT / (SERVICE + '.d')


def command(*args):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=20).stdout.strip()


def write(path, content):
    path.write_bytes(content)
    path.chmod(0o644)
    return hashlib.sha256(content).hexdigest()


def rejected(callback):
    try:
        callback()
    except (RuntimeError, ValueError, OSError):
        return
    raise AssertionError('unsafe loaded unit profile was accepted')


def verify_candidate_reload(timer_hash, candidate_hash, candidate):
    path = ROOT / SERVICE
    write(path, candidate.replace(b'PrivateTmp=yes', b'PrivateTmp=no'))
    command('systemctl', 'daemon-reload')
    assert 'PrivateTmp=no' in command('systemctl', 'show', SERVICE, '--property=PrivateTmp')
    loaded_metadata = path.stat()
    write(path, candidate)
    os.utime(path, ns=(loaded_metadata.st_atime_ns, loaded_metadata.st_mtime_ns))
    assert 'PrivateTmp=no' in command('systemctl', 'show', SERVICE, '--property=PrivateTmp')
    print('restored service with preserved mtime:',
          command('systemctl', 'show', SERVICE, '--property=NeedDaemonReload'), flush=True)
    def verify():
        return profile.verify(ROOT, TIMER, SERVICE, timer_hash, candidate_hash,
                              handoff.runner_digest, handoff.systemctl)
    assert profile.observe_files(ROOT, TIMER, SERVICE, timer_hash, candidate_hash,
                                 handoff.runner_digest, handoff.systemctl) == 'candidate'
    rejected(verify)
    command('systemctl', 'daemon-reload')
    assert 'PrivateTmp=yes' in command('systemctl', 'show', SERVICE, '--property=PrivateTmp')
    rejected(verify)


def exercise_profile(timer_hash, candidate_hash, observed):
    DROPINS.mkdir(mode=0o755)
    observed_hash = write(ROOT / SERVICE, observed)
    dropins = (('first.conf', write(DROPINS / 'first.conf', b'[Service]\nTimeoutStartSec=infinity\n')),
               ('second.conf', write(DROPINS / 'second.conf', b'[Service]\nPrivateTmp=yes\n')))
    command('systemctl', 'daemon-reload')
    def inspect():
        return profile.observe_files(ROOT, TIMER, SERVICE, timer_hash, candidate_hash,
            handoff.runner_digest, handoff.systemctl, observed_hash=observed_hash,
            observed_dropins=dropins)
    def verify():
        return profile.verify(ROOT, TIMER, SERVICE, timer_hash, candidate_hash,
            handoff.runner_digest, handoff.systemctl, observed_hash=observed_hash,
            observed_dropins=dropins)
    assert inspect() == 'observed'
    rejected(verify)
    extra = DROPINS / 'unexpected.conf'
    write(extra, b'[Service]\nNoNewPrivileges=yes\n')
    rejected(inspect)
    command('systemctl', 'daemon-reload')
    rejected(inspect)
    extra.unlink()
    command('systemctl', 'daemon-reload')
    assert inspect() == 'observed'
    path = DROPINS / 'second.conf'
    write(path, b'[Service]\nPrivateTmp=no\n')
    command('systemctl', 'daemon-reload')
    assert 'PrivateTmp=no' in command('systemctl', 'show', SERVICE, '--property=PrivateTmp')
    loaded_metadata = path.stat()
    write(path, b'[Service]\nPrivateTmp=yes\n')
    os.utime(path, ns=(loaded_metadata.st_atime_ns, loaded_metadata.st_mtime_ns))
    assert 'PrivateTmp=no' in command('systemctl', 'show', SERVICE, '--property=PrivateTmp')
    reload_state = command('systemctl', 'show', SERVICE, '--property=NeedDaemonReload')
    print('restored drop-in with preserved mtime:', reload_state, 'loaded PrivateTmp=no', flush=True)
    assert reload_state == 'NeedDaemonReload=no'
    assert inspect() == 'observed'
    rejected(verify)
    command('systemctl', 'daemon-reload')
    assert 'PrivateTmp=yes' in command('systemctl', 'show', SERVICE, '--property=PrivateTmp')
    assert inspect() == 'observed'
    rejected(verify)
    write(path, b'[Service]\nPrivateTmp=no\n')
    assert command('systemctl', 'show', SERVICE, '--property=NeedDaemonReload') == 'NeedDaemonReload=yes'
    rejected(inspect)
    write(path, b'[Service]\nPrivateTmp=yes\n')
    command('systemctl', 'daemon-reload')
    assert inspect() == 'observed'
    rejected(verify)
    command('systemctl', 'is-active', '--quiet', PEER)


def run():
    if os.geteuid() != 0 or os.environ.get('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated GitHub Actions systemd container')
    paths = (ROOT / TIMER, ROOT / SERVICE, ROOT / PEER, DROPINS)
    if any(os.path.lexists(path) for path in paths):
        raise RuntimeError('refusing to overwrite an existing unit')
    timer = f'[Timer]\nOnCalendar=hourly\nUnit={SERVICE}\n'.encode()
    candidate = b'[Service]\nType=oneshot\nExecStart=/bin/true\nRemainAfterExit=yes\nPrivateTmp=yes\n'
    observed = candidate + b'# alternate profile\n'
    peer = b'[Service]\nType=oneshot\nExecStart=/bin/true\nRemainAfterExit=yes\n'
    try:
        timer_hash = write(ROOT / TIMER, timer)
        candidate_hash = write(ROOT / SERVICE, candidate)
        write(ROOT / PEER, peer)
        command('systemctl', 'daemon-reload')
        command('systemctl', 'start', PEER)
        command('systemctl', 'start', SERVICE)
        assert profile.observe_files(ROOT, TIMER, SERVICE, timer_hash, candidate_hash,
                                     handoff.runner_digest, handoff.systemctl) == 'candidate'
        verify_candidate_reload(timer_hash, candidate_hash, candidate)
        exercise_profile(timer_hash, candidate_hash, observed)
        print('systemd unit profiles, stale reload, extra drop-in and peer isolation passed')
    finally:
        subprocess.run(['systemctl', 'stop', SERVICE, PEER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for path in paths[:3]:
            path.unlink(missing_ok=True)
        shutil.rmtree(DROPINS, ignore_errors=True)
        subprocess.run(['systemctl', 'daemon-reload'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == '__main__':
    run()
