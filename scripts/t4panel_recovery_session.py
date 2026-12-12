#!/usr/bin/env python3
"""Read an operation-bound session snapshot from a verified recovery set."""
import hashlib
import hmac
import json
from pathlib import Path

from t4panel_recovery_workspace_verify import read_private
from t4panel_webhook_config import unique_fields
import t4panel_session_transfer_format as sessions


def checked_snapshot(root, header, common):
    raw = read_private(root, 'session.json', sessions.MAX_BYTES)
    sessions.validate(raw, *common)
    digest = header.get('sessionSha256')
    if not isinstance(digest, str) or not hmac.compare_digest(digest, hashlib.sha256(raw).hexdigest()):
        raise ValueError('recovery session state changed')
    return raw


def from_closed(path, common, token):
    from t4panel_recovery_closed_verify import validate, verify
    root = Path(path)
    report = verify(root, *common, token)
    if not report['sessionStateIncluded']:
        return None
    header = validate(read_private(root, 'closed.json', 4096), *common)
    if header['schema'] != 2:
        raise ValueError('recovery session receipt changed')
    return checked_snapshot(root, header, common)


def from_complete(path, common, token):
    from t4panel_recovery_complete_verify import receipt, verify
    root = Path(path)
    report = verify(root, *common, token)
    if not report['sessionStateIncluded']:
        return None
    raw = read_private(root, 'complete.json', 4096)
    header = json.loads(raw, object_pairs_hook=unique_fields)
    if (header.get('schema') != 2 or not isinstance(header.get('telegramTag'), str)
            or not hmac.compare_digest(raw, receipt(root, *common, header['telegramTag']))):
        raise ValueError('recovery session receipt changed')
    return checked_snapshot(root, header, common)
