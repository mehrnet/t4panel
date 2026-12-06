#!/usr/bin/env python3
"""Exercise offline installation's input, ownership and journal boundaries."""
import importlib.util
import os
from pathlib import Path
import pwd
import tempfile

import t4panel_telegram_install_journal as journal
import t4panel_telegram_state_install as installer

SPEC = importlib.util.spec_from_file_location('installation_fixture', Path(__file__).with_name('test-telegram-state-install.py'))
FILES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FILES)


def run_install(args, options):
    return installer.install(*args, **options)


def unchanged(args):
    bot, token, operation, _epoch, _key, _tag, _archive, staging, journals, target = args
    assert journal.read(journals, bot, 0) is None
    assert not (target / token).exists() and not (staging / f'telegram-state-{bot}-{operation}').exists()


def test_unsafe_owner_and_modes(root, service):
    args, options = FILES.fixture(root / 'unsafe-owner', service)
    token, target = args[1], args[-1]
    target.chmod(0o777)
    FILES.rejects(lambda: run_install(args, options), ValueError, token)
    target.chmod(0o750)
    other = pwd.getpwnam('www-data')
    wrong = {'service_uid': other.pw_uid, 'service_gid': other.pw_gid}
    FILES.rejects(lambda: run_install(args, wrong), ValueError, token)
    case = target.parent
    case.chmod(0o777)
    FILES.rejects(lambda: run_install(args, options), ValueError, token)
    case.chmod(0o755)
    unchanged(args)


def test_invalid_identity_and_auth(root, service):
    args, options = FILES.fixture(root / 'invalid-auth', service)
    token = args[1]
    for index, value in ((0, '1234567890'), (2, 'not-an-operation'), (3, True), (3, 0),
                         (4, b'short'), (5, 'a' * 63), (4, b'z' * 32), (5, 'c' * 64)):
        invalid = list(args)
        invalid[index] = value
        FILES.rejects(lambda: run_install(invalid, options), ValueError, token)
    for invalid in ({'service_uid': 0, 'service_gid': service.pw_gid},
                    {'service_uid': service.pw_uid, 'service_gid': 0}):
        FILES.rejects(lambda: run_install(args, invalid), ValueError, token)
    unchanged(args)


def test_unsafe_journals(root, service):
    args, options = FILES.fixture(root / 'unsafe-journal', service)
    bot, token, _operation, _epoch, _key, _tag, archive, _staging, journals, target = args
    record = journals / f'telegram-install-{bot}.json'
    before = archive.read_bytes()
    record.symlink_to(archive)
    FILES.rejects(lambda: run_install(args, options), OSError, token)
    assert archive.read_bytes() == before and not (target / token).exists()
    record.unlink()
    record.write_text('{invalid')
    record.chmod(0o600)
    FILES.rejects(lambda: run_install(args, options), ValueError, token)
    assert record.read_text() == '{invalid' and not (target / token).exists()


def run():
    if os.geteuid() != 0:
        raise RuntimeError('installation guard fixture requires a disposable root runner')
    service = pwd.getpwnam('nobody')
    with tempfile.TemporaryDirectory(prefix='t4panel-install-guards-') as name:
        root = Path(name)
        root.chmod(0o755)
        test_unsafe_owner_and_modes(root, service)
        test_invalid_identity_and_auth(root, service)
        test_unsafe_journals(root, service)
    print('offline Telegram installation rejects invalid identities, permissions and journals')


if __name__ == '__main__':
    run()
