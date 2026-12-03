#!/usr/bin/env python3
"""Read-only observation of one bot's local webhook against protected config."""
import hmac
from pathlib import Path

from t4panel_migration_fence import assert_unfenced_root
from t4panel_scheduler_control import control_lock
import t4panel_telegram_close_journal as close_journal
import t4panel_webhook_config as config


def observe(bot, *, root=config.ROOT, state_root=Path('/var/lib/t4panel-lifecycle'), owner=0):
    """Serialize local API observation against closure and migration fencing."""
    client, target, _secret, _updates = config.load(bot, root=root, owner=owner)
    with control_lock(bot, root=state_root, owner=owner):
        assert_unfenced_root(Path(state_root), bot)
        if close_journal.read(bot, state_root, owner) is not None:
            raise RuntimeError('Telegram closure has begun; observation is fenced')
        observed = client.info()
    current = observed['url']
    # Do not expose URLs: a legacy URL may contain credentials or tokens.
    try:
        matches = hmac.compare_digest(current.encode('utf-8'), target.encode('utf-8'))
    except UnicodeError:
        from t4panel_local_webhook import WebhookUnknown
        raise WebhookUnknown('local webhook status is invalid') from None
    # A URL match alone does not establish delivery ownership or health.
    return {'botId': bot, 'urlState': 'matching' if matches else 'other' if current else 'absent',
            'pendingUpdates': observed['pending_update_count']}
