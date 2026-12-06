#!/usr/bin/env python3
"""Exercise target lifecycle and inbox fences around offline state installation."""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import tempfile
from types import SimpleNamespace

from t4panel_migration_fence import protect
from t4panel_scheduler_control import control_lock
from t4panel_telegram_fenced_install import install_fenced
import t4panel_telegram_install_journal as journal
import t4panel_telegram_close_journal as close_journal
from t4panel_update_intake import set_paused
from t4panel_update_store import UpdateStore


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FILES = load('installation_fixture', 'test-telegram-state-install.py')
LIFECYCLE = load('lifecycle_fixture', 'test-t4panel-lifecycle.py')


def reject_target_history(manager, bot, operation, epoch, call, token):
    history = manager.state_root / f'webhook-{bot}.json'
    history.write_text(json.dumps({'schema': 1, 'botId': bot, 'action': 'attach', 'phase': 'mutating',
                                   'operationId': 'c' * 32, 'configTag': 'd' * 64}))
    history.chmod(0o600)
    FILES.rejects(call, RuntimeError, token)
    history.unlink()
    record = {'schema': 1, 'botId': bot, 'operationId': operation, 'epoch': epoch,
              'configTag': 'd' * 64, 'phase': 'prepared', 'retryAt': 0}
    close_journal.write(bot, manager.state_root, 0, record)
    FILES.rejects(call, RuntimeError, token)
    (manager.state_root / f'telegram-close-{bot}.json').unlink()


def run():
    if os.geteuid() != 0:
        raise RuntimeError('fenced installation fixture requires a disposable root runner')
    service = pwd.getpwnam('nobody')
    with tempfile.TemporaryDirectory(prefix='t4panel-fenced-install-') as name:
        root = Path(name)
        root.chmod(0o755)
        args, options = FILES.fixture(root / 'files', service)
        bot, token, operation, epoch, _key, _tag, _archive, staging, journals, target = args
        control = root / 'control'
        control.mkdir(mode=0o700)
        manager, _readiness, _runtime, _locks = LIFECYCLE.fixture(control)
        inbox = root / 'inbox'
        inbox.mkdir(mode=0o700)
        UpdateStore.provision(bot, inbox, owner=0)
        store = UpdateStore(bot, inbox, owner=0)
        call = lambda values=args: install_fenced(store, manager, *values[1:], **options)
        try:
            FILES.rejects(call, RuntimeError, token)
            manager.start(bot, timeout=0)
            FILES.rejects(call, RuntimeError, token)
            manager.stop(bot, timeout=0)
            FILES.rejects(call, RuntimeError, token)
            set_paused(bot, inbox, True, owner=0)
            FILES.rejects(call, FileNotFoundError, token)
            protect(manager, bot, epoch, operation)
            wrong_epoch = list(args)
            wrong_epoch[3] = epoch + 1
            FILES.rejects(lambda: call(wrong_epoch), ValueError, token)
            wrong_operation = list(args)
            wrong_operation[2] = 'b' * 32
            FILES.rejects(lambda: call(wrong_operation), ValueError, token)
            with control_lock(bot, root=manager.state_root, owner=0):
                FILES.rejects(call, RuntimeError, token)
            other_owner = SimpleNamespace(bot=bot, owner=1)
            FILES.rejects(lambda: install_fenced(other_owner, manager, *args[1:], **options), ValueError, token)
            reject_target_history(manager, bot, operation, epoch, call, token)
            assert journal.read(journals, bot, 0) is None
            assert not (target / token).exists() and not (staging / f'telegram-state-{bot}-{operation}').exists()
            assert call()['installed']
            assert journal.read(journals, bot, 0)['phase'] == 'installed'
            assert (target / token / 'td.binlog').read_bytes() == b'synthetic closed state'
            assert manager.state(bot)['state'] == 'stopped'
            FILES.rejects(lambda: manager.start(bot, timeout=0), RuntimeError, token)
        finally:
            store.close()
    print('target lifecycle, migration and inbox fences held through offline Telegram installation')


if __name__ == '__main__':
    run()
