#!/usr/bin/env python3
"""Rehearse private config reconstruction on a disposable runner."""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
from unittest import mock

from t4panel_pilot_php_preview import CHECK
import t4panel_pilot_config_restore as restore
import t4panel_pilot_snapshot_store as store

BOT = '8863203143'
ROOT = Path('/var/lib/t4panel-pilot-config-recovery')


def reject(function):
    try:
        function()
    except (ValueError, OSError):
        return
    raise AssertionError('unsafe config reconstruction was accepted')


def failures(root, value):
    with tempfile.TemporaryDirectory(prefix='t4panel-recovery-', dir=root) as name:
        path = Path(name)
        (path / 'other').write_text('keep')
        reject(lambda: restore.materialize(path, value))
        assert (path / 'other').read_text() == 'keep'
        (path / 'other').unlink()
        reject(lambda: restore.materialize(path, {**value, 'botId': '8973044179'}))
        with mock.patch.object(restore, 'verify', side_effect=ValueError('synthetic write failure')):
            reject(lambda: restore.materialize(path, value))
        assert not list(path.iterdir())
        path.chmod(0o755)
        reject(lambda: restore.materialize(path, value))
        assert not list(path.iterdir())


def crash_recovery(helper, vault, value):
    code = '''import importlib.util, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).parent))
spec = importlib.util.spec_from_file_location('reconstruct_fixture', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
if sys.argv[3] == 'before-ready':
    original = module.restore.materialize
    def interrupt(*args):
        original(*args)
        os._exit(71)
    module.restore.materialize = interrupt
else:
    original = module.CHECK.PREP.ACCOUNT.write_new
    def interrupt(*args):
        original(*args)
        os._exit(72)
    module.CHECK.PREP.ACCOUNT.write_new = interrupt
module.prepare(sys.argv[2])
'''
    parent = CHECK.PREP.ACCOUNT.vault_fd(vault)
    try:
        tokens = [store.create(parent, value, CHECK.PREP.ACCOUNT.write_new, lambda: None) for _ in range(2)]
    finally:
        os.close(parent)
    for token, phase, expected in zip(tokens, ('before-ready', 'after-ready'), (71, 72)):
        check_crash(helper, code, token, phase, expected)


def check_crash(helper, code, token, phase, expected):
    result = subprocess.run([sys.executable, '-c', code, str(helper), token, phase],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == expected and not result.stdout
    stage = ROOT / token
    assert (stage / 'config.php').is_file()
    checked = subprocess.run([sys.executable, str(helper), '--verify', token],
                             capture_output=True, text=True, timeout=15)
    assert (checked.returncode == 0) == (phase == 'after-ready')
    assert (stage / 'ready.json').exists() == (phase == 'after-ready')
    retry = subprocess.run([sys.executable, str(helper), token], capture_output=True, text=True, timeout=15)
    assert retry.returncode != 0 and not retry.stdout
    config_before = (stage / 'config.php').stat()
    ready_before = (stage / 'ready.json').stat() if phase == 'after-ready' else None
    resumed = subprocess.run([sys.executable, str(helper), '--resume', token],
                             capture_output=True, text=True, timeout=15)
    assert resumed.returncode == 0 and json.loads(resumed.stdout)['verified'] and not resumed.stderr
    assert (stage / 'config.php').stat().st_ino == config_before.st_ino
    assert (stage / 'config.php').stat().st_mtime_ns == config_before.st_mtime_ns
    if ready_before is not None:
        assert (stage / 'ready.json').stat().st_ino == ready_before.st_ino
        assert (stage / 'ready.json').stat().st_mtime_ns == ready_before.st_mtime_ns
    again = subprocess.run([sys.executable, str(helper), '--resume', token],
                           capture_output=True, text=True, timeout=15)
    assert again.returncode == 0 and json.loads(again.stdout)['verified'] and not again.stderr


def resume_safety(helper, vault, value):
    parent = CHECK.PREP.ACCOUNT.vault_fd(vault)
    try:
        tokens = [store.create(parent, value, CHECK.PREP.ACCOUNT.write_new, lambda: None) for _ in range(4)]
    finally:
        os.close(parent)
    for token, kind in zip(tokens, ('absent', 'empty', 'partial', 'unknown')):
        stage = ROOT / token
        if kind != 'absent':
            stage.mkdir(mode=0o700)
        if kind == 'partial':
            (stage / 'config.php').write_bytes(b'partial')
        elif kind == 'unknown':
            (stage / 'other').write_bytes(b'keep')
        result = subprocess.run([sys.executable, str(helper), '--resume', token],
                                capture_output=True, text=True, timeout=15)
        assert (result.returncode == 0) == (kind in ('absent', 'empty'))
        if kind in ('partial', 'unknown'):
            name, expected = ('config.php', b'partial') if kind == 'partial' else ('other', b'keep')
            assert (stage / name).read_bytes() == expected and not (stage / 'ready.json').exists()


def verify_tampering(helper, token, config, original, value):
    check = [sys.executable, str(helper), '--verify', token]
    verified = subprocess.run(check, capture_output=True, text=True, timeout=15)
    assert verified.returncode == 0 and not verified.stderr
    assert json.loads(verified.stdout) == {'botId': BOT, 'snapshotId': token, 'verified': True, 'activated': False}
    config.write_bytes(original + b'changed')
    denied = subprocess.run(check, capture_output=True, text=True, timeout=15)
    assert denied.returncode != 0 and not denied.stdout
    config.write_bytes(original)
    os.utime(config, ns=(config.stat().st_atime_ns, value['source'][3]))
    ready = config.parent / 'ready.json'
    sealed = ready.read_bytes()
    ready.write_text('{"schema":true}')
    denied = subprocess.run(check, capture_output=True, text=True, timeout=15)
    assert denied.returncode != 0 and not denied.stdout
    ready.write_bytes(sealed)
    verified = subprocess.run(check, capture_output=True, text=True, timeout=15)
    assert verified.returncode == 0 and not verified.stderr


def exercise(token, tree, vault):
    if os.path.lexists(ROOT):
        raise RuntimeError('refusing an existing recovery root')
    original = (tree / 'config.php').read_bytes()
    parent = CHECK.PREP.ACCOUNT.vault_fd(vault)
    try:
        value = store.load(parent, token)
    finally:
        os.close(parent)
    helper = Path(__file__).with_name('reconstruct-static-pilot-config.py')
    try:
        response = subprocess.run([sys.executable, str(helper), token], capture_output=True, text=True, timeout=15)
        assert response.returncode == 0 and not response.stderr
        assert json.loads(response.stdout) == {'botId': BOT, 'snapshotId': token, 'prepared': True, 'activated': False}
        stage, config = ROOT / token, ROOT / token / 'config.php'
        assert stat.S_IMODE(stage.stat().st_mode) == 0o700 and stage.stat().st_uid == 0
        assert config.read_bytes() == original
        fd = os.open(config, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            restore.verify(fd, value)
        finally:
            os.close(fd)
        ready = json.loads((stage / 'ready.json').read_text())
        assert ready == {'schema': 1, 'snapshotId': token, 'sha256': value['sha256']}
        verify_tampering(helper, token, config, original, value)
        denied = subprocess.run([sys.executable, str(helper), token], capture_output=True, text=True, timeout=15)
        assert denied.returncode != 0 and not denied.stdout and config.read_bytes() == original
        denied = subprocess.run([sys.executable, str(helper), '../other'], capture_output=True, text=True, timeout=15)
        assert denied.returncode != 0 and not denied.stdout
        failures(ROOT, value)
        crash_recovery(helper, vault, value)
        resume_safety(helper, vault, value)
        assert (tree / 'config.php').read_bytes() == original
    finally:
        if ROOT.exists():
            shutil.rmtree(ROOT)
