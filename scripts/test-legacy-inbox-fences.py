#!/usr/bin/env python3
"""Exercise target authorization and lifecycle fences for legacy inbox import."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace

from t4panel_legacy_inbox_import import import_fenced
from t4panel_migration_fence import protect
from t4panel_scheduler_control import control_lock
import t4panel_telegram_close_journal as close_journal
from t4panel_update_dispatch import _lock as dispatch_lock
from t4panel_update_intake import lock as intake_lock, set_paused

SPEC = importlib.util.spec_from_file_location('legacy_fixture', Path(__file__).with_name('test-legacy-inbox-import.py'))
FILES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FILES)


def reject_history(manager, store, call):
    bot = store.bot
    history = manager.state_root / f'webhook-{bot}.json'
    history.write_text(json.dumps({'schema': 1, 'botId': bot, 'action': 'attach', 'phase': 'mutating',
                                   'operationId': 'c' * 32, 'configTag': 'd' * 64}))
    history.chmod(0o600)
    FILES.rejects(call, RuntimeError)
    history.unlink()
    record = {'schema': 1, 'botId': bot, 'operationId': FILES.OPERATION, 'epoch': FILES.EPOCH,
              'configTag': 'd' * 64, 'phase': 'prepared', 'retryAt': 0}
    close_journal.write(bot, manager.state_root, 0, record)
    FILES.rejects(call, RuntimeError)
    (manager.state_root / f'telegram-close-{bot}.json').unlink()


def check_fences(manager, store, snapshot, tag):
    call = lambda: FILES.do_import(manager, store, snapshot, tag)
    FILES.rejects(call, RuntimeError)
    manager.start(FILES.BOT, timeout=0)
    FILES.rejects(call, RuntimeError)
    manager.stop(FILES.BOT, timeout=0)
    FILES.rejects(call, RuntimeError)
    set_paused(FILES.BOT, store.root, True, owner=0)
    FILES.rejects(call, FileNotFoundError)
    protect(manager, FILES.BOT, FILES.EPOCH, FILES.OPERATION)
    FILES.rejects(lambda: import_fenced(store, manager, 'b' * 32, FILES.EPOCH,
                                       FILES.KEY, tag, snapshot), ValueError)
    FILES.rejects(lambda: import_fenced(store, manager, FILES.OPERATION, FILES.EPOCH + 1,
                                       FILES.KEY, tag, snapshot), ValueError)
    FILES.rejects(lambda: import_fenced(store, manager, FILES.OPERATION, FILES.EPOCH,
                                       b'z' * 32, tag, snapshot), ValueError)
    with control_lock(FILES.BOT, root=manager.state_root, owner=0):
        FILES.rejects(call, RuntimeError)
    with intake_lock(FILES.BOT, store.root, exclusive=True, owner=0):
        FILES.rejects(call, BlockingIOError)
    dispatch = dispatch_lock(store)
    try:
        FILES.rejects(call, RuntimeError)
    finally:
        os.close(dispatch)
    other_owner = SimpleNamespace(bot=FILES.BOT, owner=1)
    FILES.rejects(lambda: import_fenced(other_owner, manager, FILES.OPERATION, FILES.EPOCH,
                                       FILES.KEY, tag, snapshot), ValueError)
    reject_history(manager, store, call)
    assert store.stats()['total'] == 0
    assert call()['pending'] == 2
    assert manager.state(FILES.BOT)['state'] == 'stopped'
    FILES.rejects(lambda: manager.start(FILES.BOT, timeout=0), RuntimeError)


def run():
    if os.geteuid() != 0:
        raise RuntimeError('legacy inbox fencing fixture requires a disposable root runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-legacy-fences-') as name:
        manager, store, snapshot = FILES.setup(Path(name) / 'target')
        try:
            FILES.updates(snapshot)
            check_fences(manager, store, snapshot, FILES.signed(FILES.BOT, snapshot))
        finally:
            store.close()
    print('legacy inbox import rejects unfenced, conflicting and unauthorized target operations')


if __name__ == '__main__':
    run()
