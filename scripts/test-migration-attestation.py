#!/usr/bin/env python3
"""Exercise offline migration attestation and emit a cross-runtime test vector."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

from t4panel_migration_attestation import attest_source
from t4panel_migration_fence import protect

BOT = '8863203143'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def rejects(callback, error):
    try:
        callback()
    except error:
        return
    raise AssertionError('unsafe migration attestation was accepted')


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-attestation-') as name:
        manager, _readiness, _runtime, _locks = FIXTURE.fixture(Path(name))
        rejects(lambda: attest_source(manager, '12345', 'pizza', 'pasta', 2, 'a' * 32, b'k' * 32), ValueError)
        assert not (manager.state_root / '12345.lock').exists()
        args = (manager, BOT, 'pizza', 'pasta', 2, 'a' * 32, b'k' * 32)
        manager.start(BOT, timeout=0)
        rejects(lambda: attest_source(*args), RuntimeError)
        manager.stop(BOT, timeout=0)
        rejects(lambda: attest_source(*args), FileNotFoundError)
        protect(manager, BOT, 2, 'a' * 32)
        result = attest_source(*args)
        assert result['proof']['bot'] == BOT and result['proof']['kind'] == 'source_runtime_stopped'
        rejects(lambda: attest_source(manager, BOT, 'pizza', 'pasta', 3, 'a' * 32, b'k' * 32), ValueError)
        marker = manager.state_root / (BOT + '.migration-fence')
        marker.write_text('{}')
        rejects(lambda: attest_source(*args), ValueError)
        return result


if __name__ == '__main__':
    result = run()
    print(json.dumps(result, separators=(',', ':')) if '--json' in sys.argv else 'migration source attestation passed')
