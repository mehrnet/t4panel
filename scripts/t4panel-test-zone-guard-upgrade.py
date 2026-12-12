#!/usr/bin/env python3
"""Switch or reconcile the guarded agent on the dedicated two-test-bot zone."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys

from t4panel_database_registry_writer import directory
from t4panel_guarded_agent_upgrade import recover, switch
from t4panel_guarded_upgrade_driver import Driver
from t4panel_guarded_upgrade_files import UpgradeFiles
from t4panel_guarded_upgrade_record import Record
import t4panel_journal_start_guard as start_guard
import t4panel_session_transfer_capability as capability
from t4panel_test_guard_upgrade_host import Host, NEW, OLD

PREVIOUS = Path('/root/t4panel-artifacts/journal-enable-428c1e4')
OLD_TOOLS = {
    PREVIOUS / 't4panel-test-zone-journal.py': 'b0f6495d4460b395db6e22682b4fb857167aaf668b194e072a171b27660b73f3',
    PREVIOUS / 't4panel_test_journal_guard.py': '641f4222486d8b9c2325b82138a7064925a331818bf578ed1030b3bd80d9ebf9',
    PREVIOUS / 't4panel_live_agent_identity.py': '815499feda708afa88f8b994a83642380b9dcf28eea333273b2df2b5e8a154f9',
    Path('/root/t4panel-artifacts/session-revocation-198c126/t4panel-session-revocation-rollout.py'):
        '87c1927290035c07cc017a9f6128e7f653b52b82674dc2b4c318bdf2f2bd4a87',
    Path('/root/t4panel-artifacts/f88f945/t4panel-git-upgrade-f88f945.py'):
        'cd28c91fe058379cf3ee91b5e8b749a8751af97ae213f4476289b263c8257288',
}
RELEASES = Path('/opt/t4panel-agent/releases')
GUARD = Path('/opt/t4panel-agent/journal-import-guard/deploy/t4panel-agent-journal-import-guard.conf.example')
GUARD_HASH = '552d028dfa43b621e4a62adb7bc7cf0e44834aa3d3e545cdaa5586eba410f33a'
POLICY = Path('/etc/t4panel-agent/journal-import/compatible.json')
DROPIN = Path('/etc/systemd/system/t4panel-agent.service.d/journal-import-guard.conf')
PIN = Path('/etc/t4panel-agent/session-revocation-agent.sha256')
CURRENT = Path('/opt/t4panel-agent/current')
RECORDS = Path('/root/t4panel-artifacts/guarded-upgrade-819fc2e')


def verified(path, expected):
    parent = directory(path.parent, 0)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=parent)
        try:
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or before.st_nlink != 1
                    or before.st_mode & 0o022 or not 0 < before.st_size <= 1024 * 1024):
                raise ValueError('unsafe guarded upgrade tool')
            with os.fdopen(fd, 'rb', closefd=False) as source:
                data = source.read(1024 * 1024 + 1)
            after = os.fstat(fd)
            named = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            stamp = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
            if (len(data) != before.st_size or stamp(before) != stamp(after) or stamp(before) != stamp(named)
                    or hashlib.sha256(data).hexdigest() != expected):
                raise ValueError('guarded upgrade tool changed or its checksum differs')
            return data
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def prior_module():
    for path, digest in OLD_TOOLS.items():
        verified(path, digest)
    sys.path.insert(0, str(PREVIOUS))
    spec = importlib.util.spec_from_file_location('checked_test_zone_journal', PREVIOUS / 't4panel-test-zone-journal.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name, digest in module.FILES.items():
        module.checked_file(PREVIOUS / name, digest)
    for name, digest in module.PREVIOUS.items():
        module.checked_file(Path(name), digest)
    return module


def driver():
    guard = verified(GUARD, GUARD_HASH)
    files = UpgradeFiles(CURRENT, PIN, POLICY, DROPIN, RELEASES / '428c1e4', RELEASES / '819fc2e', OLD, NEW, guard)
    ledger = Record(RECORDS, files)
    host = Host(prior_module(), start_guard, capability, POLICY)
    return Driver(files, ledger, host)


def main():
    if os.geteuid() != 0 or len(sys.argv) != 2 or sys.argv[1] not in ('--check', '--apply', '--recover'):
        raise ValueError('root and --check, --apply or --recover are required')
    active = driver()
    result = recover(active) if sys.argv[1] == '--recover' else switch(active, check_only=sys.argv[1] == '--check')
    print(json.dumps(result, separators=(',', ':')))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('test-zone guarded upgrade stopped: ' + type(error).__name__, file=sys.stderr)
        raise SystemExit(1)
