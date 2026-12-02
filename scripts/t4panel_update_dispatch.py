#!/usr/bin/env python3
"""One bot-scoped inbox dispatch; not connected to a live supervisor."""
import fcntl
import math
import os
import stat

import t4panel_update_fastcgi as fastcgi


def _lock(store):
    path = store.root / f'dispatch-{store.bot}.lock'
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    info = os.fstat(descriptor)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != store.owner
            or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
        os.close(descriptor)
        raise ValueError('unsafe update dispatch lock')
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return descriptor
    except BlockingIOError:
        os.close(descriptor)
        return None


def _release(store, lease, update_id, state):
    if store.nack(lease, [update_id]) != 1:
        state = 'lease_lost'
    return {'state': state, 'updateId': update_id}


def _uncertain(store, lease, update_id):
    state = 'uncertain' if store.mark_uncertain(lease, update_id) else 'lease_lost'
    return {'state': state, 'updateId': update_id}


def dispatch_one(store, *, tree_root, socket_root, script, host, secret_token,
                 can_run, timeout=30, deliver=fastcgi.post, remote_addr='127.0.0.1', query_params=None):
    """Dispatch one update. The caller must supply a trusted lifecycle guard."""
    if type(timeout) not in (int, float) or not 0 < timeout <= 270:
        raise ValueError('invalid update dispatch timeout')
    lock = _lock(store)
    if lock is None:
        return {'state': 'busy'}
    try:
        if not can_run(store.bot):
            return {'state': 'stopped'}
        if store.has_started():
            return {'state': 'blocked_uncertain' if store.uncertain() else 'blocked_inflight'}
        lease, rows = store.claim(limit=1, lease_seconds=math.ceil(timeout) + 30)
        if not rows:
            return {'state': 'waiting' if store.stats()['total'] else 'idle'}
        update_id, update = rows[0]
        if not store.mark_started(lease, update_id):
            return {'state': 'lease_lost', 'updateId': update_id}
        try:
            status = deliver(store.bot, tree_root, socket_root, script, update,
                             timeout=timeout, host=host, secret_token=secret_token, owner=store.owner,
                             remote_addr=remote_addr, query_params=query_params)
        except fastcgi.DeliveryUnavailable:
            return _release(store, lease, update_id, 'retryable')
        except (ValueError, OSError):
            return _release(store, lease, update_id, 'configuration_error')
        except fastcgi.DeliveryUnknown:
            return _uncertain(store, lease, update_id)
        if type(status) is not int or not 200 <= status < 300:
            return _uncertain(store, lease, update_id)
        state = 'succeeded' if store.ack(lease, [update_id]) == 1 else 'lease_lost'
        return {'state': state, 'updateId': update_id}
    finally:
        os.close(lock)
