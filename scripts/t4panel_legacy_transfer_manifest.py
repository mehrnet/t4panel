#!/usr/bin/env python3
"""Validate the bounded manifest for a legacy inbox and evidence transfer."""
import hashlib
import hmac
import json

from t4panel_legacy_inbox_capture import sign_captured
from t4panel_legacy_inbox_scan import MAX_DONE, MAX_PENDING, _update_id, fallback_done, scan
from t4panel_legacy_journal_compare import _catalog, _numeric, _raw_pending
from t4panel_legacy_journal_evidence import verify
from t4panel_migration_fence import OPERATION

MAX_HEADER = 8 * 1024 * 1024
FIELDS = {'schema', 'botId', 'operationId', 'epoch', 'generation', 'pending', 'done'}


def manifest(bot, operation, epoch, generation, snapshot):
    pending = sorted(f'{item[0]}.json' for item in snapshot['pending'])
    done = sorted([str(item[0]) for item in snapshot['done']] + [item[0] for item in snapshot['fallbackDone']])
    return {'schema': 1, 'botId': bot, 'operationId': operation, 'epoch': epoch,
            'generation': generation, 'pending': pending, 'done': done}


def validate(value, bot, operation, epoch, generation):
    if (not isinstance(value, dict) or set(value) != FIELDS or type(value['schema']) is not int or value['schema'] != 1
            or value['botId'] != bot or value['operationId'] != operation or type(value['epoch']) is not int
            or value['epoch'] != epoch or value['generation'] != generation
            or not isinstance(operation, str) or not OPERATION.fullmatch(operation)
            or not isinstance(generation, str) or not OPERATION.fullmatch(generation)
            or not isinstance(value['pending'], list) or not isinstance(value['done'], list)
            or len(value['pending']) > MAX_PENDING or len(value['done']) > MAX_DONE):
        raise ValueError('invalid legacy transfer manifest')
    for category in ('pending', 'done'):
        names = value[category]
        if any(not isinstance(name, str) for name in names) or names != sorted(set(names)):
            raise ValueError('invalid legacy transfer filenames')
        for name in names:
            if category == 'done' and fallback_done(name):
                continue
            _update_id(name, '.json' if category == 'pending' else '')
    encoded = json.dumps(value, separators=(',', ':')).encode('ascii')
    if len(encoded) > MAX_HEADER:
        raise ValueError('legacy transfer manifest is too large')
    return value


def verified(wrapper, evidence_root, bot, operation, epoch, generation, key, *, owner=0):
    """Verify source evidence and the exact private capture without activation."""
    signed = sign_captured(bot, operation, epoch, generation, key, wrapper, owner=owner)
    evidence = verify(evidence_root, bot, operation, epoch, generation, key, owner=owner)
    if not hmac.compare_digest(signed['digest'], evidence['inboxDigest']):
        raise ValueError('journal evidence belongs to a different inbox snapshot')
    snapshot_root = wrapper / 'snapshot'
    snapshot = scan(snapshot_root, owner)
    if not hmac.compare_digest(snapshot['digest'], signed['digest']):
        raise ValueError('legacy inbox changed during transfer verification')
    pending, _done, _fallback, _extras = _catalog(snapshot, evidence)
    for record in evidence['records']:
        if record['key'] in pending:
            number = _numeric(record['key'])
            if number is None:
                raise ValueError('invalid journaled pending update')
            digest = hashlib.sha256(_raw_pending(snapshot_root, number, owner).strip()).hexdigest()
            if not hmac.compare_digest(digest, record['payloadSha256']):
                raise ValueError('journal evidence conflicts with captured pending content')
    if scan(snapshot_root, owner)['digest'] != signed['digest']:
        raise ValueError('legacy inbox changed during transfer verification')
    return signed, evidence, validate(manifest(bot, operation, epoch, generation, snapshot),
                                      bot, operation, epoch, generation)
