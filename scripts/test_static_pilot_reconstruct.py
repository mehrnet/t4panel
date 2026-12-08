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
        check = [sys.executable, str(helper), '--verify', token]
        verified = subprocess.run(check, capture_output=True, text=True, timeout=15)
        assert verified.returncode == 0 and not verified.stderr
        assert json.loads(verified.stdout) == {'botId': BOT, 'snapshotId': token, 'verified': True, 'activated': False}
        config.write_bytes(original + b'changed')
        denied = subprocess.run(check, capture_output=True, text=True, timeout=15)
        assert denied.returncode != 0 and not denied.stdout
        config.write_bytes(original)
        os.utime(config, ns=(config.stat().st_atime_ns, value['source'][3]))
        ready_path = stage / 'ready.json'
        sealed = ready_path.read_bytes()
        ready_path.write_text('{"schema":true}')
        denied = subprocess.run(check, capture_output=True, text=True, timeout=15)
        assert denied.returncode != 0 and not denied.stdout
        ready_path.write_bytes(sealed)
        verified = subprocess.run(check, capture_output=True, text=True, timeout=15)
        assert verified.returncode == 0 and not verified.stderr
        denied = subprocess.run([sys.executable, str(helper), token], capture_output=True, text=True, timeout=15)
        assert denied.returncode != 0 and not denied.stdout and config.read_bytes() == original
        denied = subprocess.run([sys.executable, str(helper), '../other'], capture_output=True, text=True, timeout=15)
        assert denied.returncode != 0 and not denied.stdout
        failures(ROOT, value)
        assert (tree / 'config.php').read_bytes() == original
    finally:
        if ROOT.exists():
            shutil.rmtree(ROOT)
