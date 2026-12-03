#!/usr/bin/env python3
"""Isolated durable webhook handoff candidate; not wired to live lifecycle."""
import hashlib
import hmac
import json
from pathlib import Path
import secrets

import t4panel_webhook_config as config
import t4panel_webhook_journal as journal
from t4panel_webhook_transition import decide
from t4panel_lifecycle import checked_bot
from t4panel_migration_fence import assert_unfenced_root
from t4panel_scheduler_control import control_lock
import t4panel_telegram_close_journal as close_journal


class HandoffPending(RuntimeError):
    """The transition needs reconciliation; no automatic mutation is safe."""


def config_tag(client, target, secret, updates):
    payload = json.dumps([client._host, client._port, target, secret, updates],
                         ensure_ascii=True, separators=(',', ':')).encode()
    return hmac.new(client._token.encode(), b't4panel-webhook-config-v1\0' + payload,
                    hashlib.sha256).hexdigest()


def url_state(client, target):
    current = client.info()['url']
    try:
        matches = hmac.compare_digest(current.encode(), target.encode())
    except UnicodeError:
        raise HandoffPending('webhook observation is invalid') from None
    return 'matching' if matches else 'other' if current else 'absent'


def preflight(bot, action, state, *, config_root=config.ROOT):
    checked_bot(bot)
    if action not in ('attach', 'withdraw'):
        raise ValueError('invalid webhook transition action')
    client, target, secret, updates = config.load(bot, root=config_root)
    tag = config_tag(client, target, secret, updates)
    if state is not None and not hmac.compare_digest(state['configTag'], tag):
        raise HandoffPending('webhook configuration changed; reconciliation required')
    observed = url_state(client, target)
    if state is not None and state['action'] != action:
        prior = 'matching' if state['action'] == 'attach' else 'absent'
        if state['phase'] != 'confirmed' or observed != prior:
            raise HandoffPending('existing webhook transition requires reconciliation')
        phase = 'prepared'
    else:
        phase = state['phase'] if state is not None else 'prepared'
    if decide(action, phase, observed) not in ('persist_intent', 'complete'):
        raise HandoffPending('webhook transition requires reconciliation')


def run(bot, action, root, *, config_root=config.ROOT):
    """Serialize direct calls with migration and closure controls."""
    checked_bot(bot)
    with control_lock(bot, root=root):
        return run_locked(bot, action, root, config_root=config_root)


def run_locked(bot, action, root, *, config_root=config.ROOT):
    """Run once with the scheduler control lock already held.

    Callers must separately fence bot execution. This candidate cannot prove
    delivery or coordinate external writers.
    """
    checked_bot(bot)
    if action not in ('attach', 'withdraw'):
        raise ValueError('invalid webhook transition action')
    with journal.lock(bot, root):
        assert_unfenced_root(Path(root), bot)
        if close_journal.read(bot, root, 0) is not None:
            raise RuntimeError('Telegram closure has begun; webhook calls are fenced')
        client, target, secret, updates = config.load(bot, root=config_root)
        tag = config_tag(client, target, secret, updates)
        state = journal.read(bot, root)
        if state is None:
            state = {'schema': 1, 'botId': bot, 'action': action, 'phase': 'prepared',
                     'operationId': secrets.token_hex(16), 'configTag': tag}
            journal.write(bot, state, root)
        if not hmac.compare_digest(state['configTag'], tag):
            raise HandoffPending('existing webhook transition requires reconciliation')
        observed = url_state(client, target)
        if state['action'] != action:
            prior = 'matching' if state['action'] == 'attach' else 'absent'
            if state['phase'] != 'confirmed' or observed != prior:
                raise HandoffPending('existing webhook transition requires reconciliation')
            state = {'schema': 1, 'botId': bot, 'action': action, 'phase': 'prepared',
                     'operationId': secrets.token_hex(16), 'configTag': tag}
            journal.write(bot, state, root)
        decision = decide(action, state['phase'], observed)
        if decision == 'complete':
            return {'botId': bot, 'phase': 'confirmed'}
        if decision != 'persist_intent':
            raise HandoffPending('webhook transition requires reconciliation')
        state['phase'] = 'mutating'
        journal.write(bot, state, root)
        if action == 'attach':
            client.set(target, secret_token=secret, allowed_updates=updates)
        else:
            client.delete()
        expected = 'matching' if action == 'attach' else 'absent'
        if url_state(client, target) != expected:
            raise HandoffPending('webhook mutation was not confirmed')
        state['phase'] = 'confirmed'
        journal.write(bot, state, root)
        return {'botId': bot, 'phase': 'confirmed'}
