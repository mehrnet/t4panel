#!/usr/bin/env python3
"""Exercise fenced, authenticated session-state transfer on disposable files."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import pwd
import stat
import tempfile
from unittest.mock import patch

import t4panel_session_transfer_format as wire
import t4panel_session_transfer_state as transfer

BOT, PEER = '8863203143', '8973044179'
SOURCE, TARGET, EPOCH, OPERATION = 'pizza', 'sushi', 2, 'a' * 32
KEY = b'k' * 32
ACCOUNT = pwd.getpwnam('nobody')


def load_provision():
    spec = importlib.util.spec_from_file_location('session_provision', Path(__file__).with_name('provision-session-revocation.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PROVISION = load_provision()


def denied(callback):
    try:
        callback()
    except (ValueError, RuntimeError, OSError):
        return
    raise AssertionError('unsafe session transfer was accepted')


def fixture(parent, name):
    base = parent / name
    base.mkdir(mode=0o700)
    root, seals, gate = base / 'state', base / 'seals', base / 'gate'
    root.mkdir(mode=0o700)
    os.chown(root, ACCOUNT.pw_uid, ACCOUNT.pw_gid)
    seals.mkdir(mode=0o700)
    gate.mkdir(mode=0o755)
    for bot in (BOT, PEER):
        PROVISION.provision(root, bot, ACCOUNT.pw_uid, ACCOUNT.pw_gid, seals=seals)
        marker = gate / (bot + '.denied')
        marker.touch(mode=0o644)
        marker.chmod(0o644)
    return root, seals, gate


def set_state(root, bot, cutoff, latest):
    (root / (bot + '.cutoff')).write_text(f'{cutoff} {latest}\n')


def export(paths, **changes):
    return transfer.export_state(*paths, ACCOUNT.pw_uid, changes.get('bot', BOT), SOURCE, TARGET,
                                 EPOCH, OPERATION, changes.get('key', KEY))


def merge(paths, raw, **changes):
    return transfer.merge_state(*paths, ACCOUNT.pw_uid, ACCOUNT.pw_gid, changes.get('bot', BOT),
                                SOURCE, TARGET, EPOCH, OPERATION, changes.get('key', KEY), raw)


def format_checks(raw):
    value = wire.validate(raw, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY)
    assert (value['cutoff'], value['latestIssued']) == (800, 1000)
    denied(lambda: wire.validate(raw, PEER, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    denied(lambda: wire.validate(raw, BOT, TARGET, SOURCE, EPOCH, OPERATION, KEY))
    denied(lambda: wire.validate(raw, BOT, SOURCE, TARGET, EPOCH + 1, OPERATION, KEY))
    denied(lambda: wire.validate(raw, BOT, SOURCE, TARGET, EPOCH, 'b' * 32, KEY))
    denied(lambda: wire.validate(raw, BOT, SOURCE, TARGET, EPOCH, OPERATION, b'x' * 32))
    denied(lambda: wire.validate(raw + b' ', BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    denied(lambda: wire.validate(b'{' + b' ' * 4096, BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    changed = json.loads(raw)
    changed['cutoff'] += 1
    denied(lambda: wire.validate(wire.encoded(changed), BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY))
    denied(lambda: wire.build(BOT, SOURCE, TARGET, EPOCH, OPERATION, KEY, True, 1))


def boundary_checks(paths):
    root, seals, gate = paths
    denied(lambda: transfer.export_state(root, root, gate, ACCOUNT.pw_uid, BOT, SOURCE, TARGET,
                                         EPOCH, OPERATION, KEY))
    marker = gate / (BOT + '.denied')
    marker.unlink()
    denied(lambda: export(paths))
    marker.touch(mode=0o644)
    marker.chmod(0o644)
    lock = root / (BOT + '.lock')
    with lock.open('rb') as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        denied(lambda: export(paths))
    os.chown(lock, ACCOUNT.pw_uid, 0)
    try:
        denied(lambda: export(paths))
    finally:
        os.chown(lock, ACCOUNT.pw_uid, ACCOUNT.pw_gid)
    seal = seals / (BOT + '.seal')
    saved = seal.read_bytes()
    seal.write_bytes(b'wrong\n')
    denied(lambda: export(paths))
    seal.write_bytes(saved)
    cutoff, original = root / (BOT + '.cutoff'), root / (BOT + '.saved')
    cutoff.rename(original)
    cutoff.symlink_to(PEER + '.cutoff')
    try:
        denied(lambda: export(paths))
    finally:
        cutoff.unlink()
        original.rename(cutoff)


def merge_checks(source, target):
    source_root, _, _ = source
    target_root, _, _ = target
    set_state(source_root, BOT, 800, 1000)
    set_state(target_root, BOT, 500, 1200)
    peer_before = (target_root / (PEER + '.cutoff')).read_bytes()
    raw = export(source)
    format_checks(raw)
    result = merge(target, raw)
    assert result['changed'] and (result['cutoff'], result['latestIssued']) == (800, 1200)
    assert not merge(target, raw)['changed']
    assert (target_root / (PEER + '.cutoff')).read_bytes() == peer_before
    info = (target_root / (BOT + '.cutoff')).stat()
    assert (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (ACCOUNT.pw_uid, ACCOUNT.pw_gid, 0o600)
    denied(lambda: merge(target, raw, key=b'x' * 32))
    denied(lambda: transfer.merge_state(*target, ACCOUNT.pw_uid, ACCOUNT.pw_gid + 1, BOT,
                                        SOURCE, TARGET, EPOCH, OPERATION, KEY, raw))
    assert (target_root / (BOT + '.cutoff')).read_text() == '800 1200\n'
    set_state(source_root, BOT, 1500, 1700)
    raw = export(source)
    original = os.fsync
    def fail_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError('synthetic directory sync failure')
        return original(fd)
    with patch.object(transfer.os, 'fsync', side_effect=fail_directory):
        denied(lambda: merge(target, raw))
    assert (target_root / (BOT + '.cutoff')).read_text() == '1500 1700\n'
    assert not merge(target, raw)['changed']
    assert (target_root / (PEER + '.cutoff')).read_bytes() == peer_before


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-session-transfer-') as name:
        root = Path(name)
        source, target = fixture(root, 'source'), fixture(root, 'target')
        boundary_checks(source)
        merge_checks(source, target)
    print('authenticated session transfer preserved stricter state, fences and peer isolation')


if __name__ == '__main__':
    main()
