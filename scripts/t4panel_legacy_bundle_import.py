#!/usr/bin/env python3
"""Import and review a received legacy bundle while the target remains fenced."""
import os
from pathlib import Path

from t4panel_legacy_inbox_import import import_fenced
from t4panel_legacy_inbox_scan import MAX_DONE, MAX_PENDING
from t4panel_legacy_journal_compare import compare
from t4panel_legacy_journal_evidence import MAX_RECORDS
from t4panel_legacy_transfer_files import names, verify_tree


class ReviewIncomplete(RuntimeError):
    """The import succeeded, but its read-only comparison needs to be repeated."""


def import_bundle(store, manager, operation, epoch, generation, key, bundle, *, source, target, offset=0, limit=100):
    """Validate the entire bundle, import uncertain work, then report a bounded page."""
    if (os.geteuid() != 0 or manager.root_uid != 0 or store.owner != 0
            or type(offset) is not int or type(limit) is not int
            or not 0 <= offset <= MAX_RECORDS + MAX_PENDING + MAX_DONE or not 1 <= limit <= 100):
        raise ValueError('invalid legacy bundle import request')
    bot, bundle = store.bot, Path(bundle)
    signed, _evidence, _manifest = verify_tree(bundle, bot, operation, epoch, generation, key,
                                               source=source, target=target)
    inbox, evidence = (bundle / name for name in names(bot, operation))
    imported = import_fenced(store, manager, operation, epoch, key, signed['tag'], inbox / 'snapshot')
    try:
        report = compare(store, manager, operation, epoch, generation, key, evidence, inbox, offset=offset, limit=limit)
    except Exception as error:
        raise ReviewIncomplete('import applied but journal review did not complete; keep the target fenced') from error
    return {'botId': bot, 'operationId': operation, 'import': imported, 'review': report, 'safeToActivate': False}
