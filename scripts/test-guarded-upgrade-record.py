#!/usr/bin/env python3
"""Exercise durable guarded-upgrade records with synthetic release identities."""
import importlib.util
import os
from pathlib import Path
import signal
import sys
import tempfile
from unittest.mock import patch

import t4panel_guarded_upgrade_record as records
import t4panel_guarded_upgrade_stage as staging


def load_fixture():
    spec = importlib.util.spec_from_file_location('guarded_files_test', Path(__file__).with_name('test-guarded-upgrade-files.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIXTURE = load_fixture()


def interrupted(ledger):
    for selected in ('file:opened', 'file:staged', 'file:published'):
        child = os.fork()
        if child == 0:
            def kill(boundary):
                if boundary == selected:
                    os.kill(os.getpid(), signal.SIGKILL)
            def publish(path, value, mode, *, replace, **_kwargs):
                staging.publish(path, value, mode, replace=replace, fault=kill)
            with patch.object(records, 'publish', side_effect=publish):
                ledger.save('stopped')
            os._exit(2)
        _, status = os.waitpid(child, 0)
        assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL
        assert ledger.load() in ('prepared', 'stopped')
        ledger.save('stopped')
        assert ledger.load() == 'stopped' and not os.path.lexists(staging.stage(ledger.path))


def conflicts(root, files, ledger):
    original = ledger.path.read_bytes()
    ledger.path.write_bytes(original.replace(b'"schema":1', b'"schema":2'))
    FIXTURE.denied(ledger.load)
    ledger.path.write_bytes(original)
    different = records.Record(root / 'records', files)
    different.identity['oldSha256'] = 'f' * 64
    FIXTURE.denied(different.load)
    pending = staging.stage(ledger.path)
    pending.write_bytes(b'unknown'); pending.chmod(0o600)
    FIXTURE.denied(lambda: ledger.save('configured'))
    assert pending.read_bytes() == b'unknown' and ledger.load() == 'stopped'
    pending.unlink()
    ledger.path.chmod(0o644)
    FIXTURE.denied(ledger.load)
    ledger.path.chmod(0o600)
    assert ledger.load() == 'stopped'


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    with tempfile.TemporaryDirectory(prefix='t4-guarded-record-') as name:
        root = Path(name); root.chmod(0o755)
        files = FIXTURE.fixture(root)
        (root / 'records').mkdir(mode=0o700)
        ledger = records.Record(root / 'records', files)
        assert ledger.load(missing=True) is None
        ledger.save('prepared')
        FIXTURE.denied(lambda: ledger.save('prepared'))
        interrupted(ledger)
        conflicts(root, files, ledger)
        ledger.save('configured')
        assert ledger.load() == 'configured'
    print('guarded upgrade records recovered interruptions and rejected changed identities')


if __name__ == '__main__':
    if len(sys.argv) != 1:
        raise SystemExit('usage: test-guarded-upgrade-record.py')
    main()
