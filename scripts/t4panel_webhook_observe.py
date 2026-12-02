#!/usr/bin/env python3
"""Read-only observation of one bot's local webhook against protected config."""
import hmac

import t4panel_webhook_config as config


def observe(bot, *, root=config.ROOT, owner=0):
    client, target, _secret, _updates = config.load(bot, root=root, owner=owner)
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
