#!/usr/bin/env python3
"""Upgrade the already-guarded agent on the dedicated two-test-bot zone."""
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

from t4panel_database_registry_writer import directory
from t4panel_guarded_agent_upgrade import recover, switch
from t4panel_guarded_upgrade_driver import Driver
from t4panel_guarded_upgrade_files import UpgradeFiles
from t4panel_guarded_upgrade_record import Record
from t4panel_telegram_install_paths import private_root
import t4panel_journal_start_guard as start_guard
import t4panel_session_transfer_capability as capability
import t4panel_test_guard_upgrade_host as pilot


BASELINE = 'bc940020155a9d271dc4483021087cf29696b9bf591d285d64357cf6d63a6075'
RELEASE = Path('/opt/t4panel-agent/releases')
RECORD_ROOT = Path('/root/t4panel-artifacts/guarded-upgrades')


class Host(pilot.Host):
    def reload(self):
        # The existing guard drop-in and service unit remain byte-for-byte unchanged.
        pass


def previous():
    path = Path(__file__).with_name('t4panel-test-zone-guard-upgrade.py')
    spec = importlib.util.spec_from_file_location('prior_guarded_upgrade', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def record_directory(digest):
    parent = directory(RECORD_ROOT.parent, 0)
    os.close(parent)
    for path in (RECORD_ROOT, RECORD_ROOT / digest):
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
        private_root(path, 0)
    return RECORD_ROOT / digest


def driver(digest):
    if not re.fullmatch(r'[0-9a-f]{64}', digest, re.ASCII) or digest == BASELINE:
        raise ValueError('invalid candidate executable checksum')
    prior = previous()
    guard = prior.verified(prior.GUARD, prior.GUARD_HASH)
    pilot.OLD, pilot.NEW = BASELINE, digest
    files = UpgradeFiles(prior.CURRENT, prior.PIN, prior.POLICY, prior.DROPIN,
                         RELEASE / '819fc2e', RELEASE / ('sha256-' + digest),
                         BASELINE, digest, guard, existing_guard=True)
    ledger = Record(record_directory(digest), files)
    host = Host(prior.prior_module(), start_guard, capability, prior.POLICY, existing_guard=True)
    return Driver(files, ledger, host)


def main():
    if os.geteuid() != 0 or len(sys.argv) != 3 or sys.argv[1] not in ('--check', '--apply', '--recover'):
        raise ValueError('root, --check/--apply/--recover and a candidate checksum are required')
    active = driver(sys.argv[2])
    result = recover(active) if sys.argv[1] == '--recover' else switch(active, check_only=sys.argv[1] == '--check')
    print(json.dumps(result, separators=(',', ':')))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('test-zone agent upgrade stopped: ' + type(error).__name__, file=sys.stderr)
        raise SystemExit(1)
