#!/usr/bin/env python3
"""Exercise serialized update dispatch and ambiguous execution recovery."""
import fcntl
import os
from pathlib import Path
import tempfile

import t4panel_update_dispatch as dispatch
from t4panel_update_fastcgi import DeliveryUnavailable, DeliveryUnknown
from t4panel_update_store import UpdateStore

BOT = '8863203143'


def send(store, deliver, *, allowed=True):
    return dispatch.dispatch_one(store, tree_root='/unused', socket_root='/unused', script='bot.php',
                                 host='bot.example', secret_token='secret', can_run=lambda _bot: allowed,
                                 deliver=deliver)


def result(value):
    def deliver(*_args, **_kwargs):
        if isinstance(value, BaseException):
            raise value
        return value
    return deliver


def run():
    now = [100]
    with tempfile.TemporaryDirectory(prefix='t4panel-dispatch-') as name:
        root = Path(name)
        UpdateStore.provision(BOT, root, owner=os.geteuid())
        store = UpdateStore(BOT, root, owner=os.geteuid(), clock=lambda: now[0])
        try:
            assert send(store, result(200)) == {'state': 'idle'}
            store.enqueue({'update_id': 1})
            assert send(store, result(200), allowed=False) == {'state': 'stopped'}
            lock_path = root / ('dispatch-' + BOT + '.lock')
            descriptor = os.open(lock_path, os.O_RDWR)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                assert send(store, result(200)) == {'state': 'busy'}
            finally:
                os.close(descriptor)
            assert send(store, result(DeliveryUnavailable('down'))) == {'state': 'retryable', 'updateId': 1}
            assert not store.has_started()
            assert send(store, result(200)) == {'state': 'succeeded', 'updateId': 1}
            assert not store.enqueue({'update_id': 1})
            store.enqueue({'update_id': 2})
            assert send(store, result(DeliveryUnknown('lost'))) == {'state': 'uncertain', 'updateId': 2}
            assert store.uncertain() == [{'updateId': 2, 'startedAt': 100}]
            store.enqueue({'update_id': 3})
            assert send(store, result(200)) == {'state': 'blocked_uncertain'}
        finally:
            store.close()
        store = UpdateStore(BOT, root, owner=os.geteuid(), clock=lambda: now[0])
        try:
            assert send(store, result(200)) == {'state': 'blocked_uncertain'}
            lease = store.db.execute('SELECT lease_id FROM updates WHERE update_id=2').fetchone()[0]
            assert store.nack(lease, [2]) == 1  # Synthetic operator has established retry safety.
            assert send(store, result(200)) == {'state': 'succeeded', 'updateId': 2}
            assert send(store, result(503)) == {'state': 'uncertain', 'updateId': 3}
            assert send(store, result(200)) == {'state': 'blocked_uncertain'}
            lease = store.db.execute('SELECT lease_id FROM updates WHERE update_id=3').fetchone()[0]
            assert store.ack(lease, [3]) == 1  # Synthetic operator resolved the result.
            store.enqueue({'update_id': 4})
            try:
                send(store, result(SystemExit('simulated worker crash')))
            except SystemExit:
                pass
            else:
                raise AssertionError('simulated crash was not propagated')
        finally:
            store.close()
        store = UpdateStore(BOT, root, owner=os.geteuid(), clock=lambda: now[0])
        try:
            assert send(store, result(200)) == {'state': 'blocked_inflight'}
            now[0] = 161
            assert send(store, result(200)) == {'state': 'blocked_uncertain'}
            assert store.uncertain() == [{'updateId': 4, 'startedAt': 100}]
        finally:
            store.close()
    print('serialized dispatch, durable uncertain outcome and restart fencing passed')


if __name__ == '__main__':
    run()
