#!/usr/bin/env python3
"""Register and dispatch private recovery workspace commands."""
from pathlib import Path

ACTIONS = ('prepare-workspace', 'verify-workspace', 'inspect-workspace', 'plan-workspace-identities',
           'prepare-mapped-workspace', 'verify-mapped-workspace', 'inspect-mapped-workspace', 'check-mapped-target',
           'prepare-complete-workspace', 'verify-complete-workspace', 'inspect-complete-workspace',
           'check-complete-target', 'prepare-from-closed', 'verify-coordinated-complete',
           'apply-session-from-closed', 'apply-session-from-complete')


def register(commands, common):
    for action in ACTIONS:
        parser = commands.add_parser(action, parents=[common])
        if action not in ('verify-complete-workspace', 'inspect-complete-workspace', 'check-complete-target',
                          'apply-session-from-complete'):
            parser.add_argument('--capture-dir', required=True)
        if action not in ('plan-workspace-identities', 'verify-coordinated-complete', 'apply-session-from-closed'):
            parser.add_argument('--workspace-dir', required=True)
        if action in ('plan-workspace-identities', 'prepare-mapped-workspace', 'prepare-complete-workspace',
                      'prepare-from-closed'):
            parser.add_argument('--mapping-file', required=True)
        if action in ('prepare-complete-workspace', 'verify-complete-workspace', 'inspect-complete-workspace',
                        'check-complete-target', 'prepare-from-closed', 'verify-coordinated-complete',
                        'apply-session-from-closed', 'apply-session-from-complete'):
            parser.add_argument('--webhook-config-dir', required=True)
        if action in ('apply-session-from-closed', 'apply-session-from-complete'):
            for name in ('session-root', 'session-seals', 'gate-root', 'agent-sha256', 'agent-user', 'agent-group'):
                parser.add_argument('--' + name, required=True)
            parser.add_argument('--control-root', default='/var/lib/t4panel-lifecycle')
            parser.add_argument('--agent-unit', choices=('t4panel-agent.service', 't8panel-agent.service'), required=True)
        if action == 'prepare-complete-workspace':
            parser.add_argument('--telegram-archive', required=True)
            parser.add_argument('--telegram-tag', required=True)


def run(args, key):
    common = (args.bot_id, args.source, args.target, args.epoch, args.operation, key)
    if args.command in ('apply-session-from-closed', 'apply-session-from-complete'):
        from t4panel_session_transfer_command import apply
        return apply(args, key)
    if args.command == 'verify-coordinated-complete':
        from t4panel_recovery_closed_verify import verify as verify_closed
        from t4panel_webhook_config import load
        client, _target, _secret, _updates = load(args.bot_id, root=args.webhook_config_dir)
        return verify_closed(args.capture_dir, *common, client._token)
    if args.command in ('prepare-complete-workspace', 'verify-complete-workspace', 'inspect-complete-workspace',
                        'check-complete-target', 'prepare-from-closed'):
        from t4panel_recovery_complete import inspect as inspect_complete, names as complete_names, prepare as prepare_complete
        from t4panel_recovery_complete_verify import verify as verify_complete
        from t4panel_webhook_config import load
        client, _target, _secret, _updates = load(args.bot_id, root=args.webhook_config_dir)
        if args.command == 'prepare-from-closed':
            import json
            from t4panel_recovery_session import from_closed
            from t4panel_recovery_workspace_verify import read_private
            from t4panel_webhook_config import unique_fields
            root = Path(args.capture_dir)
            session = from_closed(root, common, client._token)
            tag = json.loads(read_private(root, 'closed.json', 4096), object_pairs_hook=unique_fields)['telegramTag']
            archive = root / 'telegram' / f'telegram-state-{args.bot_id}-{args.operation}.tar.gz'
            return prepare_complete(root / 'source', args.workspace_dir, *common, args.key_file,
                                    args.mapping_file, archive, tag, client._token, session=session)
        if args.command == 'prepare-complete-workspace':
            return prepare_complete(args.capture_dir, args.workspace_dir, *common, args.key_file, args.mapping_file,
                                    args.telegram_archive, args.telegram_tag, client._token)
        if args.command == 'inspect-complete-workspace':
            return inspect_complete(args.workspace_dir, *common, client._token)
        path = Path(args.workspace_dir) / complete_names(args.bot_id, args.operation)[1]
        result = verify_complete(path, *common, client._token)
        if args.command == 'verify-complete-workspace':
            return result
        from t4panel_recovery_complete_target import check
        return {**result, **check(path, *common)}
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
