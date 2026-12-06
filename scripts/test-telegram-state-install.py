#!/usr/bin/env python3
"""Exercise offline installation using synthetic state and disposable service users."""
import os
from pathlib import Path
import pwd
import subprocess
import tempfile
from threading import Event, Thread
from unittest.mock import patch

import t4panel_telegram_install_journal as journal
import t4panel_telegram_install_paths as paths
import t4panel_telegram_state_install as installer
from t4panel_telegram_state_snapshot import capture

BOT = '8863203143'
OTHER = '8973044179'
KEY = b'k' * 32


def rejects(callback, expected, token):
    try:
        callback()
    except expected as error:
        assert token not in str(error) and token.split(':', 1)[1] not in str(error)
        return
    raise AssertionError('unsafe Telegram state installation was accepted')


def fixture(root, user, bot=BOT, operation='a' * 32):
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    source, archives, staging, journals, target = (root / part for part in
                                                    ('source', 'archives', 'staging', 'journals', 'target'))
    for private in (archives, staging, journals):
        private.mkdir(mode=0o700)
    for service in (source, target):
        service.mkdir(mode=0o750)
        os.chown(service, user.pw_uid, user.pw_gid)
    token = bot + ':' + 'A' * 24
    tree = source / token
    tree.mkdir(mode=0o700)
    os.chown(tree, user.pw_uid, user.pw_gid)
    data = tree / 'td.binlog'
    data.write_bytes(b'synthetic closed state')
    data.chmod(0o600)
    os.chown(data, user.pw_uid, user.pw_gid)
    receipt = capture(bot, token, operation, KEY, source, archives,
                      service_uid=user.pw_uid, service_gid=user.pw_gid)
    archive = archives / f'telegram-state-{bot}-{operation}.tar.gz'
    args = (bot, token, operation, 7, KEY, receipt['tag'], archive, staging, journals, target)
    options = {'service_uid': user.pw_uid, 'service_gid': user.pw_gid}
    return args, options


def run_install(args, options):
    return installer.install(*args, **options)


def read_as(user, path):
    return subprocess.run(['runuser', '-u', user, '--', 'cat', str(path)],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)


def test_success(root, user):
    args, options = fixture(root / 'success', user)
    bot, token, operation, _epoch, _key, _tag, _archive, staging, journals, target = args
    result = run_install(args, options)
    assert result == {'botId': bot, 'operationId': operation, 'epoch': 7, 'installed': True}
    assert token not in str(result) and journal.read(journals, bot, 0)['phase'] == 'installed'
    destination = target / token / 'td.binlog'
    assert destination.read_bytes() == b'synthetic closed state'
    assert destination.stat().st_uid == user.pw_uid and destination.stat().st_gid == user.pw_gid
    assert read_as('nobody', destination).stdout == b'synthetic closed state'
    assert read_as('www-data', destination).returncode != 0
    assert read_as('nobody', staging / f'telegram-state-{bot}-{operation}' / 'database.sql').returncode != 0
    before = destination.stat().st_ino
    rejects(lambda: run_install(args, options), OSError, token)
    assert destination.stat().st_ino == before and destination.read_bytes() == b'synthetic closed state'


def test_conflicts(root, user):
    args, options = fixture(root / 'existing', user)
    bot, token, operation, _epoch, _key, _tag, _archive, staging, journals, target = args
    (target / token).symlink_to('/does-not-exist')
    rejects(lambda: run_install(args, options), OSError, token)
    assert (target / token).is_symlink() and journal.read(journals, bot, 0) is None
    assert not (staging / f'telegram-state-{bot}-{operation}').exists()
    args, options = fixture(root / 'staging-link', user)
    bot, token, operation, _epoch, _key, _tag, _archive, staging, journals, target = args
    (staging / f'telegram-state-{bot}-{operation}').symlink_to(target)
    rejects(lambda: run_install(args, options), OSError, token)
    assert journal.read(journals, bot, 0) is None and not (target / token).exists()


def test_authentication_and_paths(root, user):
    args, options = fixture(root / 'invalid', user)
    bot, token, operation, epoch, key, tag, archive, staging, journals, target = args
    wrong = list(args)
    wrong[1] = OTHER + ':' + 'A' * 24
    rejects(lambda: run_install(wrong, options), ValueError, token)
    wrong = list(args)
    wrong[-1] = root / 'target-link'
    wrong[-1].symlink_to(target, target_is_directory=True)
    rejects(lambda: run_install(wrong, options), ValueError, token)
    wrong = list(args)
    wrong[-1] = staging
    rejects(lambda: run_install(wrong, options), ValueError, token)
    with archive.open('ab') as stream:
        stream.write(b'tampered')
    rejects(lambda: run_install(args, options), ValueError, token)
    assert journal.read(journals, bot, 0) is None and not (target / token).exists()


def test_interrupted_publication(root, user):
    args, options = fixture(root / 'interrupted', user)
    bot, token, _operation, _epoch, _key, _tag, _archive, _staging, journals, target = args
    publish = paths.publish_new
    def interrupted(*values):
        publish(*values)
        raise OSError('synthetic interruption after rename')
    with patch.object(paths, 'publish_new', side_effect=interrupted):
        rejects(lambda: run_install(args, options), RuntimeError, token)
    assert journal.read(journals, bot, 0)['phase'] == 'prepared'
    assert (target / token / 'td.binlog').read_bytes() == b'synthetic closed state'
    rejects(lambda: run_install(args, options), OSError, token)


def test_collision_after_journal(root, user):
    args, options = fixture(root / 'collision', user)
    bot, token, _operation, _epoch, _key, _tag, _archive, _staging, journals, target = args
    publish = paths.publish_new
    def collide(*values):
        (target / token).mkdir()
        (target / token / 'sentinel').write_bytes(b'preserved')
        publish(*values)
    with patch.object(paths, 'publish_new', side_effect=collide):
        rejects(lambda: run_install(args, options), RuntimeError, token)
    assert journal.read(journals, bot, 0)['phase'] == 'prepared'
    assert (target / token / 'sentinel').read_bytes() == b'preserved'
    rejects(lambda: run_install(args, options), OSError, token)


def test_target_replacement(root, user):
    args, options = fixture(root / 'target-change', user)
    bot, token, _operation, _epoch, _key, _tag, _archive, _staging, journals, target = args
    previous = target.parent / 'previous-target'
    publish = paths.publish_new
    def replace(*values):
        target.rename(previous)
        target.mkdir(mode=0o750)
        os.chown(target, user.pw_uid, user.pw_gid)
        publish(*values)
    with patch.object(paths, 'publish_new', side_effect=replace):
        rejects(lambda: run_install(args, options), RuntimeError, token)
    assert journal.read(journals, bot, 0)['phase'] == 'prepared'
    assert (previous / token / 'td.binlog').read_bytes() == b'synthetic closed state'
    assert not (target / token).exists()
    rejects(lambda: run_install(args, options), OSError, token)


def test_completion_record_failure(root, user):
    args, options = fixture(root / 'journal-failure', user)
    bot, token, _operation, _epoch, _key, _tag, _archive, _staging, journals, target = args
    write = journal.write
    def interrupted(*values, **keywords):
        if not keywords['initial']:
            raise OSError('synthetic completion failure')
        return write(*values, **keywords)
    with patch.object(journal, 'write', side_effect=interrupted):
        rejects(lambda: run_install(args, options), RuntimeError, token)
    assert journal.read(journals, bot, 0)['phase'] == 'prepared'
    assert (target / token / 'td.binlog').read_bytes() == b'synthetic closed state'
    rejects(lambda: run_install(args, options), OSError, token)


def test_concurrent_attempt(root, user):
    args, options = fixture(root / 'concurrent', user, OTHER)
    bot, token, _operation, _epoch, _key, _tag, _archive, staging, journals, target = args
    peer_args, peer_options = fixture(root / 'concurrent-peer', user, BOT)
    peer_args = list(peer_args)
    peer_args[7:10] = [staging, journals, target]
    peer_token = peer_args[1]
    started, release, failures = Event(), Event(), []
    publish = paths.publish_new
    def slow(*values):
        if values[2] == token:
            started.set()
            if not release.wait(10):
                raise RuntimeError('fixture timed out')
        publish(*values)
    def worker():
        try:
            run_install(args, options)
        except Exception as error:
            failures.append(error)
    with patch.object(paths, 'publish_new', side_effect=slow):
        thread = Thread(target=worker)
        thread.start()
        try:
            assert started.wait(10)
            rejects(lambda: run_install(args, options), OSError, token)
            assert run_install(peer_args, peer_options)['installed']
            assert (target / peer_token / 'td.binlog').read_bytes() == b'synthetic closed state'
        finally:
            release.set()
            thread.join(timeout=15)
    assert not thread.is_alive() and not failures
    assert journal.read(journals, bot, 0)['phase'] == 'installed'
    assert (target / token / 'td.binlog').read_bytes() == b'synthetic closed state'


def run():
    if os.geteuid() != 0:
        raise RuntimeError('installation fixture requires a disposable root runner')
    user = pwd.getpwnam('nobody')
    with tempfile.TemporaryDirectory(prefix='t4panel-telegram-install-') as name:
        root = Path(name)
        root.chmod(0o755)
        test_success(root, user)
        test_conflicts(root, user)
        test_authentication_and_paths(root, user)
        test_interrupted_publication(root, user)
        test_collision_after_journal(root, user)
        test_target_replacement(root, user)
        test_completion_record_failure(root, user)
        test_concurrent_attempt(root, user)
    print('offline Telegram installation preserves private state and fences uncertain retries')


if __name__ == '__main__':
    run()
