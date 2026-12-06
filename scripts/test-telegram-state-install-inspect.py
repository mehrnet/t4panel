#!/usr/bin/env python3
"""Exercise read-only observations of offline Telegram install interruptions."""
import importlib.util
import os
from pathlib import Path
import pwd
import tempfile
from unittest.mock import patch

import t4panel_telegram_install_inspect as observer
import t4panel_telegram_install_paths as paths

SPEC = importlib.util.spec_from_file_location('installation_fixture', Path(__file__).with_name('test-telegram-state-install.py'))
FILES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FILES)


def observe(args, options):
    bot, token, operation, epoch, key, tag, _archive, staging, journals, target = args
    return observer.inspect(bot, token, operation, epoch, key, tag, staging, journals, target, **options)


def test_installed(root, user):
    args, options = FILES.fixture(root / 'installed', user)
    bot, token, operation, _epoch, _key, _tag, _archive, _staging, _journals, target = args
    assert FILES.run_install(args, options)['installed']
    result = observe(args, options)
    assert result == {'botId': bot, 'operationId': operation, 'phase': 'installed',
                      'stagingTree': 'missing', 'targetTree': 'expected',
                      'executionDrained': 'unknown', 'safeToActivate': False}
    assert token not in str(result) and token.split(':', 1)[1] not in str(result)
    for index, value in ((1, bot + ':' + 'B' * 24), (3, 8), (4, b'z' * 32), (5, 'c' * 64)):
        invalid = list(args)
        invalid[index] = value
        FILES.rejects(lambda: observe(invalid, options), ValueError, token)
    (target / token).rename(target / 'moved')
    result = observe(args, options)
    assert result['targetTree'] == 'missing' and result['stagingTree'] == 'missing'
    assert result['safeToActivate'] is False


def test_interrupted(root, user):
    args, options = FILES.fixture(root / 'interrupted', user)
    token = args[1]
    publish = paths.publish_new
    def interrupted(*values):
        publish(*values)
        raise OSError('synthetic interruption')
    with patch.object(paths, 'publish_new', side_effect=interrupted):
        FILES.rejects(lambda: FILES.run_install(args, options), RuntimeError, token)
    result = observe(args, options)
    assert result['phase'] == 'prepared' and result['stagingTree'] == 'missing'
    assert result['targetTree'] == 'expected' and result['safeToActivate'] is False
    FILES.rejects(lambda: FILES.run_install(args, options), OSError, token)


def test_conflicting_target(root, user):
    args, options = FILES.fixture(root / 'conflict', user)
    token, target = args[1], args[-1]
    publish = paths.publish_new
    def collide(*values):
        (target / token).symlink_to('/does-not-exist')
        publish(*values)
    with patch.object(paths, 'publish_new', side_effect=collide):
        FILES.rejects(lambda: FILES.run_install(args, options), RuntimeError, token)
    result = observe(args, options)
    assert result['phase'] == 'prepared' and result['stagingTree'] == 'expected'
    assert result['targetTree'] == 'other' and result['safeToActivate'] is False
    assert (target / token).is_symlink()


def run():
    if os.geteuid() != 0:
        raise RuntimeError('installation observation fixture requires a disposable root runner')
    user = pwd.getpwnam('nobody')
    with tempfile.TemporaryDirectory(prefix='t4panel-install-inspect-') as name:
        root = Path(name)
        root.chmod(0o755)
        test_installed(root, user)
        test_interrupted(root, user)
        test_conflicting_target(root, user)
    print('Telegram installation observations remain scoped, private and non-authorizing')


if __name__ == '__main__':
    run()
