#!/usr/bin/env python3
"""Bounded local Telegram Bot API webhook operations; no live controller wiring."""
import http.client
import ipaddress
import json
import re
from urllib.parse import urlsplit


TOKEN = re.compile(r'([1-9][0-9]{0,19}):[A-Za-z0-9_-]{20,128}\Z', re.ASCII)
SECRET = re.compile(r'[A-Za-z0-9_-]{1,256}\Z', re.ASCII)
MAX_REPLY = 64 * 1024


class WebhookUnknown(RuntimeError):
    """The local API did not return a trustworthy result; mutation may have applied."""


class WebhookRejected(RuntimeError):
    """The local API returned a definite rejection without exposing its contents."""


class WebhookRateLimited(WebhookRejected):
    """A definite Telegram rate limit with a bounded server-provided retry delay."""
    def __init__(self, retry_after):
        super().__init__('local Telegram Bot API rate limited the request')
        self.retry_after = retry_after


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate local API response field')
        result[key] = value
    return result


def loopback_host(host):
    if not isinstance(host, str):
        raise ValueError('local API address must be a numeric loopback IP')
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError('local API address must be a numeric loopback IP') from None
    if not address.is_loopback:
        raise ValueError('local API address must be a numeric loopback IP')
    return str(address)


def validate_target(url):
    if not isinstance(url, str) or not url or len(url) > 2048 or any(ord(c) < 33 for c in url):
        raise ValueError('invalid local webhook target')
    try:
        parsed = urlsplit(url)
        port = parsed.port
        if (parsed.scheme != 'http' or parsed.username is not None or parsed.password is not None
                or parsed.hostname is None or parsed.fragment or port is None or not 1 <= port <= 65535):
            raise ValueError('invalid local webhook target')
        loopback_host(parsed.hostname)
    except ValueError:
        raise ValueError('invalid local webhook target') from None
    return url


class LocalWebhook:
    def __init__(self, bot_id, token, *, host='127.0.0.1', port=48081, timeout=5):
        match = TOKEN.fullmatch(token) if isinstance(token, str) else None
        if match is None or match.group(1) != bot_id:
            raise ValueError('bot token does not match the requested bot')
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('invalid local API port')
        if type(timeout) not in (int, float) or not 0 < timeout <= 30:
            raise ValueError('invalid local API timeout')
        self._token = token
        self._host = loopback_host(host)
        self._port = port
        self._timeout = timeout

    def _call(self, method, payload, *, max_reply=MAX_REPLY):
        connection = http.client.HTTPConnection(self._host, self._port, timeout=self._timeout)
        try:
            body = json.dumps(payload, separators=(',', ':')).encode('utf-8')
            connection.request('POST', f'/bot{self._token}/{method}', body,
                               {'Content-Type': 'application/json'})
            response = connection.getresponse()
            raw = response.read(max_reply + 1)
            if len(raw) > max_reply or response.status not in (200, 429):
                raise WebhookUnknown('local webhook request outcome is unknown')
            data = json.loads(raw, object_pairs_hook=_unique_fields)
            if not isinstance(data, dict) or type(data.get('ok')) is not bool:
                raise WebhookUnknown('local webhook request outcome is unknown')
            if not data['ok']:
                parameters = data.get('parameters')
                delay = parameters.get('retry_after') if isinstance(parameters, dict) else None
                if (data.get('error_code') == 429 and type(data.get('error_code')) is int
                        and type(delay) is int and 1 <= delay <= 600):
                    raise WebhookRateLimited(delay)
                if response.status != 200:
                    raise WebhookUnknown('local webhook request outcome is unknown')
                raise WebhookRejected('local Telegram Bot API rejected the webhook request')
            if response.status != 200:
                raise WebhookUnknown('local webhook request outcome is unknown')
            if 'result' not in data:
                raise WebhookUnknown('local webhook request outcome is unknown')
            return data['result']
        except (OSError, http.client.HTTPException, UnicodeError, ValueError):
            raise WebhookUnknown('local webhook request outcome is unknown') from None
        finally:
            connection.close()

    def info(self):
        result = self._call('getWebhookInfo', {})
        if (not isinstance(result, dict) or not isinstance(result.get('url'), str)
                or type(result.get('pending_update_count')) is not int
                or result['pending_update_count'] < 0):
            raise WebhookUnknown('local webhook status is invalid')
        return {'url': result['url'], 'pending_update_count': result['pending_update_count']}

    def delete(self, *, drop_pending_updates=False):
        if type(drop_pending_updates) is not bool:
            raise ValueError('drop_pending_updates must be boolean')
        result = self._call('deleteWebhook', {'drop_pending_updates': drop_pending_updates})
        if result is not True:
            raise WebhookUnknown('local webhook delete outcome is unknown')

    def close(self):
        """Request local Bot API closure; callers must separately fence and journal ownership."""
        if self.info()['url']:
            raise RuntimeError('local webhook must be withdrawn before close')
        result = self._call('close', {})
        if result is not True:
            raise WebhookUnknown('local Bot API close outcome is unknown')

    def set(self, target, *, secret_token=None, allowed_updates=None, drop_pending_updates=False):
        payload = {'url': validate_target(target), 'drop_pending_updates': drop_pending_updates}
        if type(drop_pending_updates) is not bool:
            raise ValueError('drop_pending_updates must be boolean')
        if secret_token is not None:
            if not isinstance(secret_token, str) or not SECRET.fullmatch(secret_token):
                raise ValueError('invalid webhook secret token')
            payload['secret_token'] = secret_token
        if allowed_updates is not None:
            if (not isinstance(allowed_updates, list) or len(allowed_updates) > 128
                    or any(not isinstance(item, str) or not re.fullmatch(r'[a-z_]{1,64}', item)
                           for item in allowed_updates) or len(set(allowed_updates)) != len(allowed_updates)):
                raise ValueError('invalid allowed update types')
            payload['allowed_updates'] = allowed_updates
        result = self._call('setWebhook', payload)
        if result is not True:
            raise WebhookUnknown('local webhook set outcome is unknown')
