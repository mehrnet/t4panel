mod access_epoch;
mod access_gate;
mod audit;
mod bot_id;
mod browser_grant;
mod database;
mod database_edit;
mod database_edit_config;
mod database_export;
mod database_import;
mod database_import_limit;
mod database_import_preview;
mod database_integrity;
mod database_query;
mod database_registry;
mod database_registry_file;
mod database_registry_parse;
mod database_rows;
mod database_rows_batch;
mod database_schema;
mod database_schema_fingerprint;
mod database_schema_relations;
mod database_scope;
mod database_tables;
mod database_tracked_batch;
mod database_tracked_cell;
mod database_tracked_import;
mod database_tracked_query;
mod database_tracked_row;
mod database_tracked_run;
mod database_transactional;
mod database_write_journal;
mod database_write_journal_counts;
mod database_write_journal_io;
mod epoch_transition;
mod file_download;
mod file_edits;
mod file_reads;
mod files;
mod git_history;
mod git_preview;
mod lifecycle;
mod lifecycle_state;
mod mutation_fence;
mod mutation_fence_seal;
mod php_versions;
mod scheduler;
mod scheduler_capacity;
mod scheduler_cgroup;
mod scheduler_commit;
mod scheduler_config;
mod scheduler_control;
mod scheduler_faults;
mod scheduler_job;
mod scheduler_poll;
mod scheduler_reconcile;
mod scheduler_state;
mod scheduler_wait;
mod service;
mod service_fence_capabilities;
mod session_revocation;
mod session_revocation_store;
mod shared_php;
mod update_control;
mod worktree;
mod worktree_actions;
mod worktree_copy;
mod worktree_copy_metadata;
mod worktree_lock;
mod worktree_registry;
mod worktree_save;
mod worktree_stage;
mod worktree_stage_cleanup;
mod worktree_xattr;

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    match args.as_slice() {
        [flag] if flag == "--version" => {
            println!("t4panel-agent {}", env!("CARGO_PKG_VERSION"));
            ExitCode::SUCCESS
        }
        [flag] if flag == "--build-info" => {
            println!(
                "{}",
                serde_json::json!({
                    "name": "t4panel-agent",
                    "version": env!("CARGO_PKG_VERSION"),
                    "revision": option_env!("T4PANEL_BUILD_REVISION"),
                    "target": option_env!("T4PANEL_BUILD_TARGET")
                })
            );
            ExitCode::SUCCESS
        }
        [flag] if flag == "capabilities" => {
            println!("{}", service::capabilities());
            ExitCode::SUCCESS
        }
        [flag] if flag == "scheduler" || flag == "scheduler-pilot" => match scheduler::run() {
            Ok(()) => ExitCode::SUCCESS,
            Err(error) => {
                eprintln!("Scheduler: {error}");
                ExitCode::FAILURE
            }
        },
        [flag] if flag == "serve" => match service::serve() {
            Ok(()) => ExitCode::SUCCESS,
            Err(error) => {
                eprintln!("Agent service: {error}");
                ExitCode::FAILURE
            }
        },
        _ => {
            eprintln!(
                "Usage: t4panel-agent [--version | --build-info | capabilities | serve | scheduler]"
            );
            ExitCode::from(2)
        }
    }
}

mod read_grant;
mod router_apply_status;
mod router_policy;
mod router_policy_store;
mod runtime_logs;
mod runtime_status;
mod runtime_webhook;
