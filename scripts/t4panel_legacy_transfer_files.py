#!/usr/bin/env python3
"""Private staging paths for authenticated legacy inbox evidence bundles."""
import hmac
import os
from pathlib import Path

import t4panel_legacy_transfer_binding as binding
from t4panel_legacy_transfer_manifest import verified
from t4panel_telegram_install_paths import private_root
from t4panel_update_snapshot import _sync


def names(bot, operation):
    return (f'legacy-inbox-{bot}-{operation}', f'legacy-journal-evidence-{bot}-{operation}')


def create_tree(tree, bot, operation):
    inbox, evidence = (tree / name for name in names(bot, operation))
    inbox.mkdir(mode=0o700)
    snapshot = inbox / 'snapshot'
    snapshot.mkdir(mode=0o700)
    for category in ('pending', 'done'):
        (snapshot / category).mkdir(mode=0o700)
    evidence.mkdir(mode=0o700)
    return inbox, evidence


def paths(inbox, evidence, document):
    yield inbox / 'capture.json', 4096
    yield evidence / 'evidence.json', 32 * 1024 * 1024
    for name in document['pending']:
        yield inbox / 'snapshot' / 'pending' / name, 1024 * 1024
    for name in document['done']:
        yield inbox / 'snapshot' / 'done' / name, 4096


def sync_tree(tree, inbox, evidence):
    for path in (inbox / 'snapshot' / 'pending', inbox / 'snapshot' / 'done', inbox / 'snapshot',
                 inbox, evidence, tree):
        _sync(path)


def verify_tree(tree, bot, operation, epoch, generation, key, *, source, target, owner=0):
    tree = private_root(Path(tree), owner)
    expected = names(bot, operation)
    if sorted(os.listdir(tree)) != sorted((*expected, 'transfer.json')):
        raise ValueError('legacy transfer bundle is incomplete or has extra entries')
    inbox, evidence = (tree / name for name in expected)
    transfer = binding.read(tree, bot, operation, epoch, generation, source, target, key, owner)
    signed, journal, document = verified(inbox, evidence, bot, operation, epoch, generation, key, owner=owner)
    if (transfer['manifest'] != document or not hmac.compare_digest(transfer['inboxDigest'], signed['digest'])
            or not hmac.compare_digest(transfer['evidenceTag'], journal['evidenceTag'])):
        raise ValueError('legacy transfer binding does not match captured evidence')
    if binding.read(tree, bot, operation, epoch, generation, source, target, key, owner) != transfer:
        raise ValueError('legacy transfer binding changed during verification')
    return signed, journal, document


def equivalent(left, right):
    return (hmac.compare_digest(left[0]['digest'], right[0]['digest'])
            and hmac.compare_digest(left[1]['evidenceTag'], right[1]['evidenceTag'])
            and left[2] == right[2])
