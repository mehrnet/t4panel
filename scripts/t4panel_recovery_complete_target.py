#!/usr/bin/env python3
"""Observe the destination identity of an already authenticated package."""
import json

from t4panel_recovery_identity_stage import names as mapped_names
from t4panel_recovery_target_identity import check_plan
from t4panel_recovery_workspace_verify import read_private, source_data
from t4panel_webhook_config import unique_fields


def check(path, bot, source, target, epoch, operation, key):
    _receipt, _journal, manifest, _inbox, _token = source_data(
        path / 'source', bot, source, target, epoch, operation, key)
    mapped = path / 'workspace' / mapped_names(bot, operation)[1]
    document = json.loads(read_private(mapped, 'mapping.json', 128 * 1024), object_pairs_hook=unique_fields)
    return {**check_plan(bot, manifest, document), 'operationId': operation, 'mappedSetVerified': True}
