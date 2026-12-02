#!/usr/bin/env python3
"""Exercise update dispatch against isolated bot lifecycle locks."""
import importlib.util
import fcntl
import os
from pathlib import Path
import tempfile
from threading import Event, Thread

from t4panel_update_lifecycle import dispatch_guarded
from t4panel_update_store import UpdateStore

BOT, PEER = '8863203143', '8973044179'
SPEC = importlib.util.spec_from_file_location('fixture', Path(__file__).with_name('test-t4panel-lifecycle.py'))
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


def send(store, manager, deliver):
    return dispatch_guarded(store, manager, tree_root='/unused', socket_root='/unused',
                            script='bot.php', host='bot.example', secret_token='secret', deliver=deliver)


def run():
    with tempfile.TemporaryDirectory(prefix='t4panel-update-lifecycle-') as name:
        root = Path(name)
        manager, readiness, _runtime, _locks = FIXTURE.fixture(root)
        inbox = root / 'inbox'
        inbox.mkdir(mode=0o700)
        UpdateStore.provision(BOT, inbox, owner=os.geteuid())
        store = UpdateStore(BOT, inbox, owner=os.geteuid())
        entered, release = Event(), Event()
        outcomes, errors = [], []
        try:
            store.enqueue({'update_id': 1})
            assert send(store, manager, lambda *_args, **_kwargs: 200) == {'state': 'stopped'}
            manager.start(BOT, timeout=0)
            assert send(store, manager, lambda *_args, **_kwargs: 200)['state'] == 'succeeded'
            store.enqueue({'update_id': 4})
            with open(_runtime / BOT / 'execution.lock', 'rb') as busy:
                fcntl.flock(busy, fcntl.LOCK_SH | fcntl.LOCK_NB)
                result = dispatch_guarded(store, manager, tree_root='/unused', socket_root='/unused',
                    script='bot.php', host='bot.example', secret_token='secret', timeout=0.1,
                    deliver=lambda *_args, **_kwargs: 200)
                assert result == {'state': 'uncertain', 'updateId': 4}
            store.enqueue({'update_id': 2})

            def slow_delivery(*_args, **_kwargs):
                entered.set()
                if not release.wait(10):
                    raise RuntimeError('fixture timed out')
                return 200

            def worker():
                local = UpdateStore(BOT, inbox, owner=os.geteuid())
                try:
                    outcomes.append(send(local, manager, slow_delivery))
                except BaseException as error:
                    errors.append(error)
                finally:
                    local.close()

            thread = Thread(target=worker, daemon=True)
            thread.start()
            try:
                assert entered.wait(10)
                try:
                    manager.stop(BOT, timeout=0)
                except RuntimeError as error:
                    assert 'busy' in str(error)
                else:
                    raise AssertionError('stop raced an active update dispatch')
                assert readiness.enabled(PEER)
            finally:
                release.set()
                thread.join(timeout=10)
            assert not thread.is_alive() and not errors
            assert outcomes == [{'state': 'succeeded', 'updateId': 2}]
            assert manager.stop(BOT, timeout=0)['state'] == 'stopped'
            store.enqueue({'update_id': 3})
            assert send(store, manager, lambda *_args, **_kwargs: 200) == {'state': 'stopped'}
            assert store.stats()['total'] == 1
            manager.start(BOT, timeout=0)
            assert send(store, manager, lambda *_args, **_kwargs: 200)['state'] == 'succeeded'
        finally:
            release.set()
            store.close()
    print('update dispatch lifecycle serialization and stopped-bot retention passed')


if __name__ == '__main__':
    run()
