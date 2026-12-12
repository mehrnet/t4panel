#!/usr/bin/env python3
"""Check that a running loopback agent enforces the session handoff fence."""
import http.client
import json
from pathlib import Path
import re

from t4panel_webhook_config import unique_fields

TOKEN = re.compile(rb'[0-9a-fA-F]{64}\Z', re.ASCII)
ADDRESS = re.compile(rb'127\.0\.0\.1:([0-9]{1,5})\Z', re.ASCII)


def verify(pid):
    with Path(f'/proc/{pid}/environ').open('rb') as source:
        raw = source.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise RuntimeError('agent environment exceeds limit')
    found = {}
    for item in raw.split(b'\0'):
        key, separator, value = item.partition(b'=')
        if separator and key in (b'T4PANEL_AGENT_TOKEN', b'T4PANEL_AGENT_LISTEN'):
            if key in found:
                raise RuntimeError('duplicate agent connection configuration')
            found[key] = value
    token = found.get(b'T4PANEL_AGENT_TOKEN', b'')
    address = ADDRESS.fullmatch(found.get(b'T4PANEL_AGENT_LISTEN', b'127.0.0.1:7310'))
    if not TOKEN.fullmatch(token) or address is None or not 1 <= int(address.group(1)) <= 65535:
        raise RuntimeError('invalid agent connection configuration')
    connection = http.client.HTTPConnection('127.0.0.1', int(address.group(1)), timeout=3)
    try:
        connection.request('GET', '/v1/capabilities/session-transfer-fence',
                           headers={'Authorization': 'Bearer ' + token.decode('ascii')})
        response = connection.getresponse()
        data = response.read(257)
        if response.status != 200 or len(data) > 256:
            raise RuntimeError('agent does not enforce the session transfer fence')
        value = json.loads(data, object_pairs_hook=unique_fields)
        if (not isinstance(value, dict) or set(value) != {'version', 'sessionGateRecheck'}
                or type(value['version']) is not int or value['version'] != 1
                or value['sessionGateRecheck'] is not True):
            raise RuntimeError('agent does not enforce the session transfer fence')
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise RuntimeError('agent session transfer capability is unavailable') from error
    finally:
        connection.close()
