#!/usr/bin/env python3
"""Read-only observation of one bot's local webhook against protected config."""
import hmac

import t4panel_webhook_config as config


def observe(bot, *, root=config.ROOT, owner=0):
    client, target, _secret, _updates = config.load(bot, root=root, owner=owner)
    observed = client.info()
    current = observed['url']
    # Do not expose URLs: a legacy URL may contain credentials or tokens.
    matches = hmac.compare_digest(current.encode('utf-8'), target.encode('utf-8'))
    return {'botId': bot, 'ownership': 'configured' if matches else 'other' if current else 'absent',
            'pendingUpdates': observed['pending_update_count']}
