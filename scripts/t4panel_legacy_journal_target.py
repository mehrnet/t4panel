#!/usr/bin/env python3
"""Read target inbox state without resolving or retrying updates."""
import hmac
import json
import re
import sqlite3

from t4panel_update_receipts import canonical, digest
from t4panel_webhook_config import unique_fields


def imported(store, operation, epoch, signed):
    try:
        row = store.db.execute('SELECT bot_id,epoch,source_tag,source_digest FROM legacy_inbox_imports '
                               'WHERE operation_id=?', (operation,)).fetchone()
    except sqlite3.OperationalError as error:
        raise ValueError('target has no authenticated legacy inbox import') from error
    if (row is None or row['bot_id'] != store.bot or row['epoch'] != epoch
            or not isinstance(row['source_tag'], str) or not isinstance(row['source_digest'], str)
            or not hmac.compare_digest(row['source_tag'], signed['tag'])
            or not hmac.compare_digest(row['source_digest'], signed['digest'])):
        raise ValueError('target inbox was not imported from the authenticated snapshot')


def state(store, update_id, payload):
    row = store.db.execute('SELECT payload,state,lease_id,lease_until FROM updates WHERE update_id=?',
                           (update_id,)).fetchone()
    if row is not None:
        if payload is not None:
            try:
                actual = json.loads(row['payload'], object_pairs_hook=unique_fields)
            except (TypeError, ValueError) as error:
                raise ValueError('target update payload is invalid') from error
            if canonical(actual) != canonical(payload):
                raise ValueError('target update conflicts with the captured payload')
        if row['state'] == 'queued':
            if row['lease_id'] is not None or row['lease_until'] is not None:
                raise ValueError('queued target update has an invalid lease')
            return 'queued'
        if (row['state'] != 'leased' or not isinstance(row['lease_id'], str)
                or not re.fullmatch(r'[0-9a-f]{32}', row['lease_id']) or type(row['lease_until']) is not int
                or row['lease_until'] < 0):
            raise ValueError('target update state is invalid')
        attempt = store.db.execute('SELECT lease_id FROM update_attempts WHERE update_id=?', (update_id,)).fetchone()
        if attempt is None:
            return 'leased_unstarted'
        if attempt['lease_id'] != row['lease_id']:
            raise ValueError('target update attempt does not match its lease')
        return 'uncertain' if row['lease_until'] <= int(store.clock()) else 'in_flight'
    receipt = store.db.execute('SELECT payload_hash FROM receipts WHERE update_id=?', (update_id,)).fetchone()
    if receipt is None:
        return 'missing'
    if receipt['payload_hash'] is None:
        return 'unverified_receipt'
    if not isinstance(receipt['payload_hash'], str) or not re.fullmatch(r'[0-9a-f]{64}', receipt['payload_hash']):
        raise ValueError('target receipt hash is invalid')
    if payload is not None and not hmac.compare_digest(receipt['payload_hash'], digest(canonical(payload))):
        raise ValueError('target receipt conflicts with the captured payload')
    return 'hashed_receipt' if payload is None else 'matching_receipt'


def opaque(store, operation, key):
    row = store.db.execute('SELECT operation_id FROM legacy_inbox_fallback_receipts WHERE marker_name=?', (key,)).fetchone()
    if row is None:
        return 'missing'
    if row['operation_id'] != operation:
        raise ValueError('target opaque receipt belongs to a different import')
    return 'opaque_receipt'
