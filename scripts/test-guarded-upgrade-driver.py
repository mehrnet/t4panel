#!/usr/bin/env python3
"""Check guarded driver preflight and settled-state verification."""
import importlib.util
import os
from pathlib import Path
import tempfile

from t4panel_guarded_upgrade_driver import Driver
from t4panel_guarded_upgrade_record import Record
from t4panel_guarded_upgrade_stage import stage


def load_fixture():
    spec = importlib.util.spec_from_file_location('guarded_driver_files', Path(__file__).with_name('test-guarded-upgrade-files.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Host:
    def check(self): pass
    def check_recovery(self): pass
    def confirm_baseline(self): pass
    def confirm_candidate(self): pass


def main():
    if os.geteuid() != 0 or os.getenv('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires an isolated root CI runner')
    fixture = load_fixture()
    with tempfile.TemporaryDirectory(prefix='t4-guarded-driver-') as name:
        root = Path(name); root.chmod(0o755)
        files = fixture.fixture(root)
        (root / 'records').mkdir(mode=0o700)
        ledger = Record(root / 'records', files)
        driver = Driver(files, ledger, Host())
        driver.check()
        pending = stage(files.policy)
        pending.touch(mode=0o600)
        fixture.denied(driver.check)
        assert pending.exists()
        pending.unlink()
        ledger.save('prepared'); files.install(); ledger.save('verified')
        driver.confirm_candidate()
        pending = stage(files.pin)
        pending.touch(mode=0o644); pending.chmod(0o644)
        fixture.denied(driver.confirm_candidate)
        assert pending.exists()
        pending.unlink()
        files.restore()
        fixture.denied(driver.confirm_candidate)
        driver.confirm_baseline()
    print('guarded driver rejected staged and mismatched configurations')


if __name__ == '__main__':
    main()
