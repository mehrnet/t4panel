#!/usr/bin/env python3
"""Export and resume an offline, authenticated SQL write journal transfer."""
import hashlib
import os

import t4panel_write_transfer_format as wire
from t4panel_write_transfer_io import Journal, PENDING


def export_journal(root, owner, bot, source, target, epoch, operation, key):
    wire.identity(bot, source, target, epoch, operation, key)
    with Journal(root, owner) as journal:
        if journal.pending() is not None:
            raise RuntimeError('a journal import is incomplete')
        entries = journal.records(bot)
        snapshot = wire.build(bot, source, target, epoch, operation, key, entries)
        return wire.encoded(snapshot)


def marker(value):
    return wire.encoded({'schema': 1, 'botId': value['botId'], 'operationId': value['operationId'],
                         'snapshotSha256': hashlib.sha256(wire.encoded(value)).hexdigest()})


def plan(existing, incoming):
    current = {item['operationId']: item for item in existing}
    for item in incoming:
        found = current.get(item['operationId'])
        if found is not None and found != item:
            raise ValueError('conflicting journal record')
    missing = [item for item in incoming if item['operationId'] not in current]
    if len(current) + len(missing) > wire.MAX_RECORDS:
        raise ValueError('import exceeds per-bot journal limit')
    return missing


def import_journal(root, owner, data, bot, source, target, epoch, operation, key, *, fault=lambda _stage: None):
    value = wire.decode(data, bot, source, target, epoch, operation, key)
    expected = marker(value)
    with Journal(root, owner) as journal:
        pending = journal.pending(bot, operation, expected)
        if pending is None:
            plan(journal.records(bot), value['records'])
            journal.prepare_marker(bot, operation, expected, fault)
        journal.clean_temps(bot, operation)
        missing = plan(journal.records(bot), value['records'])
        for item in missing:
            journal.publish(bot, operation, item, fault)
        if plan(journal.records(bot), value['records']):
            raise RuntimeError('journal import is incomplete')
        fault('before_complete')
        os.unlink(PENDING, dir_fd=journal.directory)
        fault('marker_removed')
        os.fsync(journal.directory)
    return {'botId': bot, 'records': len(value['records']), 'imported': len(missing),
            'safeToActivate': False}
