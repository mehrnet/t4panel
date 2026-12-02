#!/usr/bin/env python3
"""Check the isolated local receiver before attaching a test-bot webhook."""
import http.client
from pathlib import Path
from urllib.parse import urlsplit

from t4panel_update_config import load as load_delivery
from t4panel_update_status import observe
from t4panel_webhook_config import load as load_webhook

READY = frozenset(('idle', 'stopped', 'running', 'succeeded', 'waiting', 'busy'))


def check(bot, *, webhook_root, settings_root=Path('/etc/t4panel-updates'),
          status_root=Path('/run/t4panel-updates'), owner=0):
    """Require matching protected config, a fresh worker and healthy local intake."""
    try:
        _client, target, _secret, _updates = load_webhook(bot, root=webhook_root, owner=owner)
        port = urlsplit(target).port
        settings = load_delivery(bot, root=settings_root, webhook_root=webhook_root, port=port, owner=owner)
        status = observe(status_root, bot, owner=owner)
        if status['state'] not in READY:
            raise RuntimeError('local update worker is not ready')
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
        try:
            connection.request('GET', '/health/' + bot,
                               headers={'X-Telegram-Bot-Api-Secret-Token': settings['secretToken']})
            response = connection.getresponse()
            if response.status != 204 or response.read(1):
                raise RuntimeError('local update receiver is not ready')
        finally:
            connection.close()
    except (OSError, ValueError, TypeError, http.client.HTTPException):
        raise RuntimeError('cannot verify local update delivery readiness') from None
