#!/usr/bin/env python3
"""Exercise durable guarded-upgrade files with synthetic root-owned paths."""
import hashlib
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile

from t4panel_guarded_upgrade_files import UpgradeFiles
from t4panel_guarded_upgrade_stage import stage


def sha(path):
    with path.open('rb') as binary:
        return hashlib.file_digest(binary, 'sha256').hexdigest()


def fixture(root, *, existing_guard=False):
    old, new = root / 'old', root / 'new'
    old.mkdir(); new.mkdir()
    for source, target in (('/usr/bin/true', old), ('/usr/bin/false', new)):
        binary = target / 't4panel-agent'
        shutil.copyfile(source, binary); binary.chmod(0o755)
    current = root / 'current'; current.symlink_to(old, target_is_directory=True)
    config = root / 'config'; config.mkdir(mode=0o700)
    pin, policy, dropin = config / 'pin', config / 'policy', config / 'dropin'
    old_hash, new_hash = sha(old / 't4panel-agent'), sha(new / 't4panel-agent')
    pin.write_text(f'{old_hash}  {current}/t4panel-agent\n'); pin.chmod(0o644)
    files = UpgradeFiles(current, pin, policy, dropin, old, new, old_hash, new_hash,
                         b'[Service]\n# guard\n', existing_guard=existing_guard)
    if existing_guard:
        policy.write_bytes(files.baseline_policy); policy.chmod(0o600)
        dropin.write_bytes(files.guard); dropin.chmod(0o644)
    return files


def baseline(files):
    assert files.inspect() == files.baseline_state()
    assert all(not os.path.lexists(stage(path)) for path in (files.current, files.pin, files.policy, files.dropin))


def denied(callback):
    try:
        callback()
    except (ValueError, RuntimeError, OSError):
        return
    raise AssertionError('unsafe guarded upgrade state was accepted')


def interrupted(files):
    labels = ('policy', 'pin') if files.existing_guard else ('policy', 'dropin', 'pin')
    stages = tuple(label + ':' + boundary for label in labels
                   for boundary in ('opened', 'staged', 'published')) + ('link:staged', 'link:published')
    for selected in stages:
        child = os.fork()
        if child == 0:
            def kill(boundary):
                if boundary == selected:
                    os.kill(os.getpid(), signal.SIGKILL)
            files.install(kill)
            os._exit(2)
        _, status = os.waitpid(child, 0)
        assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, selected
        files.restore()
        baseline(files)


def conflicts(files):
    files.policy.write_bytes(b'foreign'); files.policy.chmod(0o600)
    denied(files.restore)
    assert files.policy.read_bytes() == b'foreign' and files.link() == str(files.baseline)
    files.policy.unlink()
    pending = stage(files.dropin)
    pending.write_bytes(b'foreign'); pending.chmod(0o644)
    denied(files.restore)
    assert pending.read_bytes() == b'foreign'
    pending.unlink()
    foreign = files.pin.parent / '.guard-upgrade-unrecognized.stage'
    foreign.write_bytes(b'foreign'); foreign.chmod(0o600)
    denied(files.restore)
    assert foreign.read_bytes() == b'foreign'
    foreign.unlink()
    files.policy.symlink_to(files.pin)
    denied(files.restore)
    assert files.policy.is_symlink()
    files.policy.unlink()
    files.pin.chmod(0o666)
    denied(files.restore)
    files.pin.chmod(0o644)
    baseline(files)


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-guarded-files-') as name:
        root = Path(name); root.chmod(0o755)
        files = fixture(root)
        baseline(files)
        interrupted(files)
        conflicts(files)
        files.install()
        assert files.inspect() == (str(files.candidate), files.new_pin, files.policy_data, files.guard)
        files.restore(); baseline(files)
    with tempfile.TemporaryDirectory(prefix='t4-existing-guard-') as name:
        root = Path(name); root.chmod(0o755)
        files = fixture(root, existing_guard=True)
        baseline(files)
        interrupted(files)
        assert files.dropin.read_bytes() == files.guard
        files.install()
        assert files.inspect() == (str(files.candidate), files.new_pin, files.policy_data, files.guard)
        files.restore(); baseline(files)
        assert files.dropin.read_bytes() == files.guard
    print('guarded upgrade files recovered each durable publication boundary')


if __name__ == '__main__':
    if len(sys.argv) != 1:
        raise SystemExit('usage: test-guarded-upgrade-files.py')
    main()
