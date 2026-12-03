#!/usr/bin/env python3
"""Exercise uncertain update resolution with real lifecycle drain locks."""
import fcntl
import importlib.util
import os
from pathlib import Path
import tempfile

from t4panel_update_resolution import resolve
from t4panel_migration_fence import protect
from t4panel_update_admin import execute
from t4panel_update_store import UpdateStore

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def rejected(callback, exception):
    try:
        callback()
    except exception:
        return
    raise AssertionError('unsafe update resolution was accepted')


def make_uncertain(store, update_id):
    store.enqueue({'update_id': update_id})
    lease, rows = store.claim(limit=1)
    assert rows[0][0] == update_id
    assert store.mark_started(lease, update_id)
    assert store.mark_uncertain(lease, update_id)


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-resolution-') as name:
        root = Path(name)
        manager, readiness, runtime, _locks = FIXTURE.fixture(root)
        inbox = root / 'inbox'
        inbox.mkdir(mode=0o700)
        UpdateStore.provision(BOT, inbox, owner=os.geteuid())
        UpdateStore.provision(PEER, inbox, owner=os.geteuid())
        store = UpdateStore(BOT, inbox, owner=os.geteuid(), clock=lambda: 100)
        peer = UpdateStore(PEER, inbox, owner=os.geteuid(), clock=lambda: 100)
        try:
            peer.enqueue({'update_id': 9})
            make_uncertain(store, 1)
            assert execute(BOT, 'list', manager, root=inbox)['uncertain'][0]['updateId'] == '1'
            assert execute(PEER, 'list', manager, root=inbox)['uncertain'] == []
            rejected(lambda: resolve(store, manager, 1, 'retry'), RuntimeError)
            assert manager.stop(BOT, timeout=0)['state'] == 'stopped'
            with open(runtime / BOT / 'execution.lock', 'rb') as busy:
                fcntl.flock(busy, fcntl.LOCK_SH | fcntl.LOCK_NB)
                rejected(lambda: resolve(store, manager, 1, 'retry'), TimeoutError)
            assert store.uncertain()[0]['updateId'] == 1
            protect(manager, BOT, 2, 'a' * 32)
            rejected(lambda: resolve(store, manager, 1, 'retry'), RuntimeError)
            assert store.uncertain()[0]['updateId'] == 1
            (manager.state_root / (BOT + '.migration-fence')).unlink()
            assert execute(BOT, 'retry', manager, root=inbox, update_id=1) == {
                'botId': BOT, 'updateId': 1, 'decision': 'retry'}
            assert store.uncertain() == []
            lease, rows = store.claim(limit=1)
            assert rows[0][0] == 1 and store.mark_started(lease, 1)
            assert store.mark_uncertain(lease, 1)
            assert resolve(store, manager, 1, 'acknowledge')['decision'] == 'acknowledge'
            assert store.stats()['total'] == 0 and not store.enqueue({'update_id': 1})
            assert [tuple(row) for row in store.db.execute(
                'SELECT update_id,decision,actor FROM update_resolutions ORDER BY id')] == [
                    (1, 'retry', BOT), (1, 'acknowledge', BOT)]
            rejected(lambda: resolve(store, manager, 1, 'retry'), ValueError)
            assert peer.stats()['total'] == 1 and readiness.enabled(PEER)
        finally:
            store.close()
            peer.close()
    print('stopped-bot resolution, drain fencing, audit and peer isolation passed')


if __name__ == '__main__':
    run()
