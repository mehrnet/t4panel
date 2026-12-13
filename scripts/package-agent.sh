#!/usr/bin/env sh
set -eu

mkdir -p "${1:?specify an output directory}"
output=$(cd "$1" && pwd)
cd "$(dirname "$0")/.."

version=$(cargo metadata --no-deps --locked --format-version 1 | node --input-type=module -e '
  import { readFileSync } from "node:fs";
  const { packages } = JSON.parse(readFileSync(0, "utf8"));
  process.stdout.write(packages.find(({ name }) => name === "t4panel-agent").version);
')
archive="t4panel-agent-source-$version.tar.gz"

tar -czf "$output/$archive" \
  Cargo.toml Cargo.lock clippy.toml crates/t4panel-agent \
  contracts/fixtures/agent-messages.json contracts/fixtures/read-grant.json
(cd "$output" && sha256sum "$archive" > "$archive.sha256")

platform=${T4PANEL_AGENT_TARGET:-$(rustc -vV | sed -n 's/^host: //p')}
revision=${T4PANEL_BUILD_REVISION:-${GITHUB_SHA:-}}
if [ -n "$revision" ] && ! printf '%s' "$revision" | LC_ALL=C grep -Eq '^[0-9a-f]{40}$'; then
  echo 'Invalid build revision' >&2
  exit 1
fi
export T4PANEL_BUILD_REVISION="$revision" T4PANEL_BUILD_TARGET="$platform"
cargo build --release --locked --package t4panel-agent --target "$platform" --target-dir "$output/build"
binary="t4panel-agent-$version-$platform.tar.gz"
tar -czf "$output/$binary" -C "$output/build/$platform/release" t4panel-agent
(cd "$output" && sha256sum "$binary" > "$binary.sha256")

router_archive="t4panel-router-$version.tar.gz"
tar -czf "$output/$router_archive" \
  scripts/apply-public-router.py scripts/public-router-readiness.py \
  scripts/router-policy-inventory.py scripts/render-public-router.py \
  deploy/t4panel-router.service deploy/t4panel-router-apply.service \
  deploy/t4panel-router-apply.path deploy/t4panel-router.example.json docs/public-router-apply.md
(cd "$output" && sha256sum "$router_archive" > "$router_archive.sha256")

runtime_archive="t4panel-runtime-config-$version.tar.gz"
tar -czf "$output/$runtime_archive" \
  scripts/t4panel_git_config.py scripts/t4panel_git_exec.py scripts/t4panel_git_sandbox.py scripts/t4panel_git_history.py scripts/t4panel_git_changes.py scripts/t4panel_git_preview.py \
  deploy/t4panel-git-history-control.py deploy/t4panel-git-history.socket deploy/t4panel-git-history@.service \
  scripts/t4panel_php_control.py deploy/t4panel-php-control.py deploy/t4panel-php-control.socket deploy/t4panel-php-control@.service \
  deploy/t4panel-agent-shared-php.conf.example \
  scripts/t4panel_lifecycle.py scripts/t4panel_migration_fence.py scripts/t4panel_migration_attestation.py scripts/t4panel_source_fence.py scripts/t4panel_access_gate.py scripts/t4panel_access_epoch.py scripts/check-t4panel-lifecycle.py \
  scripts/enable-dynamic-worktrees.sh scripts/provision-worktree-acl.sh scripts/provision-tenant-worktree.py scripts/provision-file-staging.sh \
  deploy/t4panel-agent.service deploy/t4panel-agent-dynamic-worktrees.conf deploy/t4panel-agent-write-journal.conf.example \
  deploy/t4panel-agent-session-revocation.conf.example deploy/Caddyfile.zone-browser \
  scripts/provision-session-revocation.py docs/session-revocation.md \
  deploy/t4panel-agent-file-owner.conf.example deploy/t4panel-agent-file-staging.conf.example \
  deploy/t4panel-agent-database-registry.conf.example docs/tracked-sql-writes.md docs/database-grants.md \
  scripts/check-t4panel-scheduler-owner.py \
  scripts/t4panel_scheduler_owner.py \
  scripts/t4panel_scheduler_handoff.py scripts/t4panel_scheduler_handoff_journal.py scripts/t4panel_scheduler_unit_profile.py \
  scripts/provision-mutation-fence.py scripts/adopt-mutation-fence.py scripts/t4panel_mutation_fence_seal.py scripts/provision-scheduler-state.py \
  scripts/provision-write-journal.py scripts/t4panel_journal_rollout.py \
  scripts/write-journal-transfer.py scripts/t4panel_write_transfer.py scripts/t4panel_write_transfer_io.py \
  scripts/t4panel_write_transfer_format.py scripts/t4panel_write_transfer_services.py scripts/t4panel_backup_transfer_auth.py \
  scripts/t4panel_scheduler_roster.py scripts/t4panel_scheduler_control.py scripts/t4panel_scheduler_external.py \
  scripts/t4panel_database_registry_validate.py scripts/t4panel_database_registry_writer.py scripts/provision-database-registry.py \
  scripts/t4panel_database_credential_sql.py scripts/provision-test-database-account.py \
  scripts/t4panel_pilot_static_identity.py scripts/t4panel_pilot_php_config.py scripts/t4panel-pilot-config-tokens.php \
  scripts/t4panel_pilot_fpm_identity.py scripts/t4panel_pilot_fastcgi.py scripts/t4panel_pilot_opcache.py docs/pilot-fpm-cache.md \
  scripts/t4panel_pilot_fpm_database.py scripts/probe-static-pilot-fpm-database.py \
  scripts/t4panel_pilot_config_snapshot.py scripts/t4panel_pilot_snapshot_store.py scripts/snapshot-static-pilot-config.py \
  scripts/verify-static-pilot-config-snapshot.py \
  scripts/t4panel_pilot_config_restore.py scripts/reconstruct-static-pilot-config.py \
  scripts/t4panel_database_credential_record.py scripts/check-staged-pilot-credential.py scripts/check-prepared-panel-sidecar.py \
  scripts/t4panel_pilot_php_render.py scripts/t4panel_pilot_php_preview.py scripts/t4panel_pilot_selected_php.py scripts/preview-static-pilot-config.py \
  scripts/t4panel_pilot_processes.py \
  scripts/prepare-static-pilot-database-account.py scripts/t4panel_live_agent_identity.py scripts/t4panel_session_transfer_capability.py \
  scripts/t4panel_scheduler_cgroup.py scripts/t4panel_scheduler_cli.py scripts/t4panel_scheduler_output.py \
  scripts/t4panel_local_webhook.py scripts/t4panel_webhook_config.py scripts/t4panel_webhook_observe.py \
  scripts/t4panel_pilot_sidecar.py docs/pilot-sidecar-check.md \
  deploy/t4panel-webhook-observe-control.py deploy/t4panel-webhook-observe.socket deploy/t4panel-webhook-observe@.service \
  scripts/t4panel_telegram_close.py scripts/t4panel_telegram_close_journal.py \
  scripts/t4panel_telegram_closed_capture.py \
  scripts/t4panel_telegram_state_snapshot.py scripts/t4panel_telegram_state_tls.py \
  scripts/t4panel_telegram_state_install.py scripts/t4panel_telegram_install_journal.py scripts/t4panel_telegram_install_paths.py \
  scripts/t4panel_telegram_install_inspect.py \
  scripts/t4panel_telegram_fenced_install.py \
  scripts/t4panel_backup_auth.py scripts/t4panel_backup_build.py scripts/t4panel_backup_manifest.py \
  scripts/t4panel_backup_metadata_validate.py scripts/t4panel_backup_metadata_capture.py \
  scripts/t4panel_backup_paths.py scripts/t4panel_backup_restore.py \
  scripts/t4panel_webhook_transition.py scripts/t4panel_webhook_journal.py scripts/t4panel_webhook_handoff.py \
  scripts/t4panel_webhook_lifecycle.py \
  scripts/t4panel_update_store.py scripts/t4panel_update_identity.py scripts/t4panel_update_roster.py scripts/provision-update-inbox.py \
  scripts/t4panel_legacy_inbox_scan.py scripts/t4panel_legacy_inbox_auth.py \
  scripts/t4panel_legacy_inbox_capture.py \
  scripts/t4panel_legacy_inbox_apply.py scripts/t4panel_legacy_inbox_import.py docs/legacy-inbox-import.md \
  scripts/t4panel_legacy_journal_evidence.py scripts/t4panel_legacy_journal_target.py scripts/t4panel_legacy_journal_compare.py \
  scripts/t4panel_legacy_journal_inspect.py \
  scripts/t4panel_legacy_transfer_manifest.py scripts/t4panel_legacy_transfer_binding.py scripts/t4panel_legacy_transfer_files.py scripts/t4panel_legacy_transfer_tls.py \
  scripts/t4panel_legacy_transfer_command.py scripts/t4panel_legacy_transfer_credentials.py \
  scripts/t4panel_legacy_bundle_import.py scripts/t4panel_legacy_bundle_command.py \
  scripts/t4panel_update_attempts.py scripts/t4panel_update_receipts.py \
  scripts/t4panel_update_config.py \
  scripts/t4panel_update_ingress.py scripts/t4panel_update_intake.py scripts/t4panel_update_health.py \
  scripts/t4panel_update_snapshot.py scripts/t4panel_update_compare.py scripts/t4panel_update_rollback.py \
  scripts/t4panel_update_tls.py scripts/t4panel_tls_transport.py \
  scripts/t4panel_local_updates.py scripts/t4panel_update_poll_drain.py \
  scripts/t4panel_update_rollback_reconcile.py \
  scripts/t4panel_update_restore.py scripts/t4panel_update_snapshot_auth.py scripts/t4panel_update_transfer_ledger.py \
  scripts/t4panel_update_transfer_reconcile.py \
  scripts/t4panel_update_server.py \
  scripts/t4panel_update_fastcgi.py scripts/t4panel_update_dispatch.py \
  scripts/t4panel_update_resolution.py scripts/t4panel_update_admin.py \
  scripts/t4panel_update_lifecycle.py scripts/t4panel_update_worker.py \
  scripts/t4panel_update_supervisor.py scripts/t4panel_update_runtime.py scripts/t4panel_update_status.py \
  deploy/t4panel-updates.service deploy/t4panel-updates.env.example deploy/t4panel-updates-roster.env.example \
  deploy/t4panel-telegram-api.service deploy/t4panel-telegram-api.env.example \
  scripts/t4panel_telegram_files.py scripts/t4panel_telegram_http.py scripts/t4panel_telegram_proxy.py \
  scripts/t4panel_session_bridge.py scripts/t4panel_session_bridge_auth.py deploy/t4panel-session-bridge.service \
  scripts/provision-telegram-proxy-cert.py deploy/t4panel-telegram-proxy.Caddyfile \
  deploy/t4panel-telegram-proxy.service deploy/t4panel-telegram-proxy-cert.service \
  deploy/t4panel-telegram-proxy-cert.timer docs/local-telegram-bridge.md \
  deploy/t4panel-updates-control.py deploy/t4panel-updates-control.socket deploy/t4panel-updates-control@.service \
  scripts/public-router-readiness.py \
  scripts/router-policy-inventory.py scripts/render-public-router.py \
  deploy/t4panel-lifecycle-control.py deploy/t4panel-lifecycle.socket \
  deploy/t4panel-lifecycle@.service deploy/t4panel-lifecycle.tmpfiles \
  docs/bot-lifecycle.md \
  deploy/pizza-pilot/t4panel-pilot-lock.conf \
  deploy/pizza-pilot/run-cron.sh deploy/pizza-pilot/php-paths.sh \
  deploy/pizza-pilot/t4panel-scheduler.service \
  deploy/shared-scheduler/run-cron.py deploy/shared-scheduler/t4panel_scheduler_entrypoint.py \
  deploy/shared-scheduler/bots.example.json \
  deploy/shared-scheduler/t4panel-scheduler.service \
  deploy/pizza-pilot/t4panel-8863203143-php-control.socket \
  deploy/pizza-pilot/t4panel-8863203143-php-control@.service \
  deploy/pizza-pilot/t4panel-8863203143-php.service.d/agent-socket.conf \
  deploy/pizza-pilot/php-control.py \
  scripts/render-fpm-pool.py scripts/apply-fpm-pool.py \
  scripts/shared-fpm-master.py scripts/provision-fpm-runtime.py \
  scripts/t4panel_runtime_restore.py deploy/t4panel-runtime-restore.service deploy/t4panel-runtime-restore.conf \
  scripts/reconcile-fpm-pool.py scripts/t4panel_fastcgi.py \
  deploy/t4panel-php-fpm@.service \
  deploy/runtime/php/bootstrap.php docs/shared-fpm-pools.md
(cd "$output" && sha256sum "$runtime_archive" > "$runtime_archive.sha256")

# Offline-only recovery prototype. It is not installed by the agent package and
# must not be used on live bots until lifecycle and all writers are fenced.
backup_archive="t4panel-backup-offline-$version.tar.gz"
tar -czf "$output/$backup_archive" \
  scripts/t4panel_backup_auth.py scripts/t4panel_backup_build.py \
  scripts/t4panel_backup_bundle.py scripts/t4panel_backup_manifest.py \
  scripts/t4panel_backup_metadata_validate.py scripts/t4panel_backup_metadata_capture.py \
  scripts/t4panel_backup_paths.py scripts/t4panel_backup_restore.py \
  scripts/t4panel_backup_sql.py scripts/t4panel_backup_read_lock.py scripts/t4panel_backup_inventory.py scripts/t4panel_backup_rows.py scripts/t4panel_local_webhook.py scripts/t4panel_tls_transport.py \
  scripts/t4panel_database_credential_sql.py scripts/t4panel_db_account_fence.py scripts/t4panel_db_account_fence_journal.py scripts/t4panel_db_account_fence_server.py scripts/t4panel_db_account_fence_sql.py scripts/t4panel_db_panel_binding.py scripts/t4panel_db_runtime_binding.py \
  scripts/t4panel_pilot_php_config.py scripts/t4panel-pilot-config-tokens.php \
  scripts/t4panel_backup_agent_guard.py scripts/t4panel_backup_journal_guard.py scripts/t4panel_held_flock.py scripts/t4panel_session_backup_guard.py scripts/t4panel_session_backup_format.py scripts/t4panel_session_backup_merge.py scripts/merge-session-test-backup.py scripts/t4panel_backup_capacity.py scripts/t4panel_backup_transaction.py scripts/t4panel_stopped_backup.py scripts/t4panel_stopped_backup_inputs.py scripts/t4panel_stopped_backup_set.py \
  scripts/stopped-test-bot-backup.py scripts/recover-test-bot-backup.py scripts/verify-test-bot-backup.py \
  scripts/t4panel_isolated_restore.py scripts/t4panel_verify_journal.py scripts/verify-test-bot-backup-container.py \
  scripts/seal-test-bot-backup.py scripts/t4panel_sealed_backup.py scripts/t4panel_sealed_backup_auth.py scripts/t4panel_sealed_backup_crypto.py scripts/t4panel_sealed_backup_frame.py scripts/t4panel_sealed_backup_storage.py \
  scripts/t4panel_access_epoch.py scripts/t4panel_access_gate.py scripts/t4panel_source_fence.py \
  scripts/t4panel_database_registry_validate.py scripts/t4panel_database_registry_writer.py scripts/t4panel_fastcgi.py \
  scripts/t4panel_lifecycle.py scripts/t4panel_migration_attestation.py scripts/t4panel_migration_fence.py \
  scripts/t4panel_scheduler_cgroup.py scripts/t4panel_scheduler_control.py scripts/t4panel_scheduler_external.py \
  scripts/t4panel_scheduler_owner.py scripts/t4panel_scheduler_roster.py \
  scripts/t4panel_update_attempts.py scripts/t4panel_update_dispatch.py scripts/t4panel_update_fastcgi.py \
  scripts/t4panel_update_identity.py scripts/t4panel_update_intake.py scripts/t4panel_update_receipts.py \
  scripts/t4panel_update_restore.py scripts/t4panel_update_snapshot.py scripts/t4panel_update_snapshot_auth.py \
  scripts/t4panel_update_store.py scripts/t4panel_webhook_journal.py scripts/t4panel_webhook_transition.py \
  scripts/t4panel_backup_transfer.py scripts/t4panel_backup_transfer_auth.py scripts/t4panel_backup_transfer_command.py \
  scripts/t4panel_recovery_pair.py scripts/t4panel_recovery_pair_tls.py scripts/t4panel_recovery_pair_stages.py \
  scripts/t4panel_recovery_capture.py \
  scripts/t4panel_live_recovery.py scripts/t4panel_live_agent_identity.py scripts/live-write-journal.py scripts/import-live-test-journal.py scripts/journal-import-start-guard.py scripts/t4panel_journal_start_guard.py scripts/t4panel_journal_rollback_safety.py scripts/t4panel_guarded_agent_upgrade.py scripts/t4panel_guarded_upgrade_driver.py scripts/t4panel_guarded_upgrade_record.py scripts/t4panel_guarded_upgrade_files.py scripts/t4panel_guarded_upgrade_stage.py scripts/t4panel_test_guard_upgrade_host.py scripts/t4panel-test-zone-guard-upgrade.py scripts/t4panel_live_journal_format.py scripts/t4panel_live_journal_snapshot.py scripts/t4panel_live_journal_backup.py scripts/t4panel_live_journal_import.py scripts/t4panel_live_journal_import_io.py scripts/t4panel_session_transfer_capability.py scripts/t4panel_coordinated_recovery.py scripts/t4panel_recovery_inbox.py scripts/t4panel_mutation_fence_seal.py \
  scripts/t4panel_session_transfer_format.py scripts/t4panel_session_transfer_state.py \
  scripts/t4panel_session_transfer_agent.py scripts/t4panel_session_transfer_command.py scripts/provision-epoch-transition.py \
  scripts/t4panel_recovery_inbox_tls.py scripts/t4panel_recovery_inbox_command.py scripts/t4panel_recovery_inbox_stages.py \
  scripts/t4panel_recovery_workspace.py scripts/t4panel_recovery_workspace_verify.py \
  scripts/t4panel_recovery_identity_map.py scripts/t4panel_recovery_identity_acl.py \
  scripts/t4panel_recovery_identity_apply.py scripts/t4panel_recovery_identity_stage.py scripts/t4panel_recovery_identity_verify.py \
  scripts/t4panel_recovery_complete.py scripts/t4panel_recovery_complete_copy.py scripts/t4panel_recovery_complete_verify.py scripts/t4panel_recovery_complete_target.py scripts/t4panel_recovery_session.py \
  scripts/t4panel_recovery_closed_capture.py scripts/t4panel_recovery_closed_verify.py scripts/t4panel_recovery_closed_stages.py \
  scripts/t4panel_recovery_closed_tls.py scripts/t4panel_recovery_closed_command.py \
  scripts/t4panel_recovery_target_identity.py \
  scripts/t4panel_recovery_workspace_command.py \
  scripts/transfer-recovery-pair.py \
  scripts/t4panel_write_transfer.py scripts/t4panel_write_transfer_format.py \
  scripts/t4panel_write_transfer_io.py scripts/t4panel_write_transfer_services.py \
  scripts/t4panel_legacy_transfer_credentials.py \
  scripts/t4panel_telegram_state_snapshot.py scripts/t4panel_telegram_state_tls.py scripts/t4panel_webhook_config.py \
  scripts/t4panel_telegram_state_install.py scripts/t4panel_telegram_install_journal.py scripts/t4panel_telegram_install_paths.py \
  scripts/t4panel_telegram_install_inspect.py \
  deploy/t4panel-agent-journal-import-guard.conf.example docs/live-journal-import.md docs/offline-backup-candidate.md docs/recovery-set.md docs/telegram-state-install.md docs/database-account-fence.md
(cd "$output" && sha256sum "$backup_archive" > "$backup_archive.sha256")
