#!/usr/bin/env python3
"""Exercise the isolated persistent per-bot migration start fence."""
import importlib.util
import os
from pathlib import Path
import tempfile

from t4panel_migration_fence import protect

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def rejects(callback, error):
    try:
        callback()
    except error:
        return
    raise AssertionError('unsafe migration operation was accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-migration-fence-') as name:
        manager, readiness, _runtime, _locks = FIXTURE.fixture(Path(name))
        rejects(lambda: protect(manager, '12345', 2, 'a' * 32), ValueError)
        assert not (manager.state_root / '12345.lock').exists()
        manager.start(BOT, timeout=0)
        rejects(lambda: protect(manager, BOT, 2, 'a' * 32), RuntimeError)
        manager.stop(BOT, timeout=0)
        assert protect(manager, BOT, 2, 'a' * 32)['fenced']
        rejects(lambda: manager.start(BOT, timeout=0), RuntimeError)
        assert manager.state(BOT)['state'] == 'stopped' and not readiness.enabled(BOT)
        called = []
        rejects(lambda: manager._start_with_webhook_locked(BOT, 0, lambda: called.append(True)), RuntimeError)
        assert not called
        assert readiness.enabled(PEER)
        rejects(lambda: protect(manager, BOT, 2, 'a' * 32), FileExistsError)
        marker = manager.state_root / (BOT + '.migration-fence')
        assert marker.stat().st_mode & 0o777 == 0o600
        marker.unlink()
        os.symlink('missing', marker)
        rejects(lambda: manager.start(BOT, timeout=0), RuntimeError)
    print('stopped bot migration fence blocks restart and preserves peer')


if __name__ == '__main__':
    run()
