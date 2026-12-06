#!/usr/bin/env python3
"""Bind a synthetic Botsaz capture receipt to the offline importer contract."""
import copy
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile

from t4panel_legacy_inbox_auth import verify_snapshot
from t4panel_legacy_inbox_capture import sign_captured

BOT, OPERATION, GENERATION, EPOCH = '8863203143', 'c' * 32, 'b' * 32, 2
KEY = b'k' * 32
DIGEST = '97d285840ae7ee4d18ae42a1ad4b2411c4a82f536cf592d8ebfedc96875c0a98'
# Produced independently by the CI-built Botsaz capture command in run 47708608241.
CAPTURE_TAG = 'ca3699878ebf3904d4e91053f089191d63e62a4bdc6d4b50602e52c502bd4f8c'


def rejects(callback, expected):
    try:
        callback()
    except expected:
        return
    raise AssertionError('unsafe legacy capture receipt was accepted')


def write(path, content):
    path.write_bytes(content)
    path.chmod(0o600)


def fixture(root):
    wrapper = root / f'legacy-inbox-{BOT}-{OPERATION}'
    wrapper.mkdir(mode=0o700)
    snapshot = wrapper / 'snapshot'
    snapshot.mkdir(mode=0o700)
    for category in ('pending', 'done'):
        (snapshot / category).mkdir(mode=0o700)
    pending = b'{"update_id":42,"message":{"text":"synthetic"}}\n'
    done = b'2026-01-01T00:00:00Z\n'
    write(snapshot / 'pending' / '42.json', pending)
    write(snapshot / 'done' / '41', done)
    receipt = {'botId': BOT, 'operationId': OPERATION, 'generation': GENERATION,
               'snapshot': wrapper.name + '/snapshot', 'digest': DIGEST, 'pending': 1, 'done': 1,
               'bytes': len(pending) + len(done), 'sourceComplete': False, 'executionDrained': 'unknown'}
    values = ['botsaz-legacy-capture-v1', BOT, OPERATION, GENERATION, receipt['snapshot'], DIGEST,
              '1', '1', str(receipt['bytes']), 'false', 'unknown', '']
    receipt['captureTag'] = hmac.new(KEY, '\n'.join(values).encode('ascii'), hashlib.sha256).hexdigest()
    assert receipt['captureTag'] == CAPTURE_TAG
    write(wrapper / 'capture.json', json.dumps(receipt).encode())
    return wrapper, receipt


def test_invalid_receipts(wrapper, receipt):
    path = wrapper / 'capture.json'
    for field, value in (('botId', '8973044179'), ('operationId', 'd' * 32), ('generation', 'd' * 32),
                         ('snapshot', 'other/snapshot'), ('digest', '0' * 64), ('pending', 2),
                         ('bytes', -1), ('sourceComplete', True), ('executionDrained', 'yes'),
                         ('captureTag', '0' * 64)):
        changed = copy.copy(receipt)
        changed[field] = value
        write(path, json.dumps(changed).encode())
        rejects(lambda: sign_captured(BOT, OPERATION, EPOCH, GENERATION, KEY, wrapper), ValueError)
    write(path, json.dumps(receipt).encode())
    rejects(lambda: sign_captured(BOT, OPERATION, EPOCH, 'd' * 32, KEY, wrapper), ValueError)
    rejects(lambda: sign_captured(BOT, OPERATION, EPOCH, GENERATION, b'x' * 32, wrapper), ValueError)
    incomplete = wrapper / 'INCOMPLETE'
    write(incomplete, b'partial')
    rejects(lambda: sign_captured(BOT, OPERATION, EPOCH, GENERATION, KEY, wrapper), ValueError)
    incomplete.unlink()
    path.unlink()
    path.symlink_to(wrapper / 'snapshot' / 'pending' / '42.json')
    rejects(lambda: sign_captured(BOT, OPERATION, EPOCH, GENERATION, KEY, wrapper), OSError)


def run():
    if os.geteuid() != 0:
        raise RuntimeError('capture contract fixture requires a disposable root runner')
    with tempfile.TemporaryDirectory(prefix='t4panel-capture-contract-') as name:
        root = Path(name)
        wrapper, receipt = fixture(root)
        result = sign_captured(BOT, OPERATION, EPOCH, GENERATION, KEY, wrapper)
        assert result['digest'] == DIGEST and result['sourceComplete'] is False
        assert result['executionDrained'] == 'unknown' and result['safeToActivate'] is False
        verified = verify_snapshot(BOT, OPERATION, EPOCH, KEY, result['tag'], wrapper / 'snapshot', 0)
        assert verified['digest'] == DIGEST and len(verified['pending']) == len(verified['done']) == 1
        test_invalid_receipts(wrapper, receipt)
    print('legacy capture receipt and import signature agree without authorizing activation')


if __name__ == '__main__':
    run()
