#!/usr/bin/env python3
"""Check release binding for the already-guarded test-zone operator."""
import importlib.util
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch


def load():
    script = Path(__file__).with_name('t4panel-test-zone-agent-upgrade.py')
    spec = importlib.util.spec_from_file_location('next_guarded_upgrade', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    operator = load()
    for bad in ('', 'a' * 63, 'A' * 64, '../x', operator.BASELINE):
        try:
            operator.driver(bad)
        except ValueError:
            pass
        else:
            raise AssertionError('unsafe candidate checksum was accepted')
    guard = b'[Service]\n# fixture\n'
    prior = SimpleNamespace(GUARD=Path('/guard'), GUARD_HASH='guard-hash',
                            CURRENT=Path('/current'), PIN=Path('/pin'), POLICY=Path('/policy'),
                            DROPIN=Path('/dropin'), verified=lambda *_args: guard,
                            prior_module=lambda: 'previous')
    digest = 'a' * 64
    with patch.object(operator, 'previous', return_value=prior), \
         patch.object(operator, 'record_directory', return_value=Path('/records')), \
         patch.object(operator, 'Record', return_value='ledger'), \
         patch.object(operator, 'Host', return_value='host') as host:
        driver = operator.driver(digest)
    assert driver.files.existing_guard and driver.files.baseline_dropin == guard
    assert driver.files.old_hash == operator.BASELINE and driver.files.new_hash == digest
    assert driver.files.candidate == operator.RELEASE / ('sha256-' + digest)
    assert driver.files.baseline == operator.RELEASE / '819fc2e'
    assert driver.ledger == 'ledger' and driver.host == 'host'
    assert host.call_args.kwargs['existing_guard'] is True
    with tempfile.TemporaryDirectory(prefix='t4-agent-record-') as name:
        parent = Path(name)
        parent.chmod(0o755)
        with patch.object(operator, 'RECORD_ROOT', parent / 'guarded-upgrades'):
            record = operator.record_directory(digest)
            assert record.stat().st_mode & 0o777 == 0o700
            assert record.parent.stat().st_mode & 0o777 == 0o700
            assert operator.record_directory(digest) == record
    print('existing-guard test-zone operator bound the exact baseline, candidate and retained guard')


if __name__ == '__main__':
    main()
