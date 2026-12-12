#!/usr/bin/env python3
"""Exercise bounded, nonrenewable epoch transition enrollment in isolated CI."""
import importlib.util
import os
from pathlib import Path
import pwd
import tempfile
from unittest.mock import patch

from t4panel_access_epoch import set_epoch
from t4panel_scheduler_control import control_lock


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ENROLL = load('epoch_transition_enrollment', 'provision-epoch-transition.py')
SESSIONS = load('epoch_session_enrollment', 'provision-session-revocation.py')
BOT, PEER = '8863203143', '8973044179'


def denied(callback):
    try:
        callback()
    except (ValueError, RuntimeError, OSError):
        return
    raise AssertionError('unsafe epoch transition enrollment was accepted')


def fixture(root):
    epochs, transitions, revocations, seals, gate, control = (
        root / name for name in ('epochs', 'transitions', 'revocations', 'seals', 'gate', 'control'))
    for path in (epochs, gate, control):
        path.mkdir(mode=0o755)
    for path in (transitions, revocations, seals):
        path.mkdir(mode=0o700)
    account = pwd.getpwnam('nobody')
    os.chown(revocations, account.pw_uid, account.pw_gid)
    for bot in (BOT, PEER):
        set_epoch(bot, epochs, None, 5)
        SESSIONS.provision(revocations, bot, account.pw_uid, account.pw_gid, seals=seals)
    return epochs, transitions, revocations, seals, gate, control, account.pw_uid, account.pw_gid


def enroll(bot, args, now=1000):
    return ENROLL.provision(bot, *args, clock=lambda: now)


def ordinary(root):
    args = fixture(root)
    epochs, transitions, _revocations, revocation_seals, _gate, control, _uid, _gid = args
    enrollment = revocation_seals / (BOT + '.seal')
    saved_enrollment = enrollment.read_bytes()
    enrollment.unlink()
    denied(lambda: enroll(BOT, args))
    assert not (epochs / (BOT + '.legacy')).exists()
    enrollment.write_bytes(saved_enrollment)
    enrollment.chmod(0o600)
    result = enroll(BOT, args)
    marker, seal = epochs / (BOT + '.legacy'), transitions / (BOT + '.legacy.seal')
    assert result == {'botId': BOT, 'epoch': 5, 'until': 29800, 'active': True}
    assert marker.read_bytes() == seal.read_bytes() == b'5 29800\n'
    assert enroll(BOT, args, 1001)['until'] == 29800
    denied(lambda: enroll(BOT, args, 999))
    assert not enroll(BOT, args, 29800)['active']
    with control_lock(BOT, root=control):
        denied(lambda: enroll(BOT, args))
        assert enroll(PEER, args)['active']
    saved = marker.read_bytes()
    marker.unlink()
    denied(lambda: enroll(BOT, args))
    assert not marker.exists()
    marker.write_bytes(saved)
    marker.chmod(0o644)
    seal.write_bytes(b'5 29801\n')
    denied(lambda: enroll(BOT, args))
    seal.write_bytes(saved)
    set_epoch(BOT, epochs, 5, 6)
    denied(lambda: enroll(BOT, args))
    denied(lambda: enroll('12345', args))


def interrupted(root):
    args = fixture(root)
    epochs, transitions = args[:2]
    original = ENROLL.create
    def fail(parent, name, content, mode):
        if name.endswith('.legacy'):
            raise OSError('injected marker interruption')
        return original(parent, name, content, mode)
    with patch.object(ENROLL, 'create', side_effect=fail):
        denied(lambda: enroll(BOT, args))
    assert (transitions / (BOT + '.legacy.seal')).exists()
    assert not (epochs / (BOT + '.legacy')).exists()
    denied(lambda: enroll(BOT, args, 1001))


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-epoch-transition-') as name:
        root = Path(name)
        first, second = root / 'ordinary', root / 'interrupted'
        first.mkdir(mode=0o755)
        second.mkdir(mode=0o755)
        ordinary(first)
        interrupted(second)
    print('epoch transition enrollment preserves its original deadline and rejects unsafe retries')


if __name__ == '__main__':
    main()
