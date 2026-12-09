#!/usr/bin/env python3
"""Register and dispatch private recovery workspace commands."""
from pathlib import Path

ACTIONS = ('prepare-workspace', 'verify-workspace', 'inspect-workspace', 'plan-workspace-identities',
           'prepare-mapped-workspace', 'verify-mapped-workspace', 'inspect-mapped-workspace', 'check-mapped-target')


def register(commands, common):
    for action in ACTIONS:
        parser = commands.add_parser(action, parents=[common])
        parser.add_argument('--capture-dir', required=True)
        if action != 'plan-workspace-identities':
            parser.add_argument('--workspace-dir', required=True)
        if action in ('plan-workspace-identities', 'prepare-mapped-workspace'):
            parser.add_argument('--mapping-file', required=True)


def run(args, key):
    common = (args.bot_id, args.source, args.target, args.epoch, args.operation, key)
    if args.command == 'plan-workspace-identities':
        from t4panel_recovery_identity_map import plan, read_mapping
        from t4panel_recovery_workspace_verify import source_data
        _receipt, _journal, manifest, _inbox, _token = source_data(args.capture_dir, *common)
        result = plan(manifest, read_mapping(args.mapping_file))
        return {'botId': args.bot_id, 'operationId': args.operation, 'planned': True,
                'entries': len(result['entries']), 'metadataApplied': False, 'safeToActivate': False}
    if args.command == 'prepare-workspace':
        from t4panel_recovery_workspace import prepare_workspace
        return prepare_workspace(args.capture_dir, args.workspace_dir, *common, args.key_file)
    if args.command == 'inspect-workspace':
        from t4panel_recovery_workspace import inspect_workspace
        return inspect_workspace(args.capture_dir, args.workspace_dir, *common)
    if args.command == 'verify-workspace':
        from t4panel_recovery_workspace import names
        from t4panel_recovery_workspace_verify import verify_workspace
        path = Path(args.workspace_dir) / names(args.bot_id, args.operation)[1]
        return verify_workspace(path, args.capture_dir, *common)
    if args.command == 'prepare-mapped-workspace':
        from t4panel_recovery_identity_stage import prepare as prepare_mapped
        return prepare_mapped(args.capture_dir, args.workspace_dir, *common, args.key_file, args.mapping_file)
    if args.command == 'verify-mapped-workspace':
        from t4panel_recovery_identity_stage import names as mapped_names
        from t4panel_recovery_identity_verify import verify as verify_mapped
        path = Path(args.workspace_dir) / mapped_names(args.bot_id, args.operation)[1]
        return verify_mapped(path, args.capture_dir, *common)
    if args.command == 'inspect-mapped-workspace':
        from t4panel_recovery_identity_stage import inspect as inspect_mapped
        return inspect_mapped(args.capture_dir, args.workspace_dir, *common)
    if args.command == 'check-mapped-target':
        import json
        from t4panel_recovery_identity_stage import names as mapped_names
        from t4panel_recovery_identity_verify import verify as verify_mapped
        from t4panel_recovery_target_identity import check_plan
        from t4panel_recovery_workspace_verify import read_private, source_data
        from t4panel_webhook_config import unique_fields
        path = Path(args.workspace_dir) / mapped_names(args.bot_id, args.operation)[1]
        verify_mapped(path, args.capture_dir, *common)
        _receipt, _journal, manifest, _inbox, _token = source_data(args.capture_dir, *common)
        document = json.loads(read_private(path, 'mapping.json', 128 * 1024), object_pairs_hook=unique_fields)
        return {**check_plan(args.bot_id, manifest, document), 'operationId': args.operation, 'mappedSetVerified': True}
    raise ValueError('unknown recovery workspace command')
