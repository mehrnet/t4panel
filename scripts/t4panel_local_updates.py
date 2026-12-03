#!/usr/bin/env python3
"""Bounded local Bot API polling candidate; no webhook or ownership changes."""
from t4panel_local_webhook import LocalWebhook, WebhookUnknown

MAX_REPLY = 2 * 1024 * 1024
MAX_UPDATE_ID = 9223372036854775806


class LocalUpdates(LocalWebhook):
    def next(self, offset=None):
        if offset is not None and (type(offset) is not int or not 1 <= offset <= MAX_UPDATE_ID + 1):
            raise ValueError('invalid update offset')
        payload = {'limit': 1, 'timeout': 0}
        if offset is not None:
            payload['offset'] = offset
        result = self._call('getUpdates', payload, max_reply=MAX_REPLY)
        if (not isinstance(result, list) or len(result) > 1
                or any(not isinstance(item, dict) or type(item.get('update_id')) is not int
                       or not 0 <= item['update_id'] <= MAX_UPDATE_ID for item in result)):
            raise WebhookUnknown('local update response is invalid')
        if result and offset is not None and result[0]['update_id'] < offset:
            raise WebhookUnknown('local update response regressed behind its offset')
        return result[0] if result else None
