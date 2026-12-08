//! Shared at-most-once reservation and execution for tracked database writes.
use crate::{database::Access, database_registry::Snapshot, database_write_journal as journal};
use axum::http::{HeaderMap, StatusCode};
use serde_json::Value;
use sha2::{Digest, Sha256};
use sqlx::{MySqlConnection, mysql::MySqlConnectOptions};
use std::{fs::File, sync::Arc, time::Duration};
use tokio::sync::oneshot;

pub(crate) enum Work {
    Query(String),
    Cell(crate::database_edit::Edit),
    Row(crate::database_rows::Change),
    Batch(crate::database_rows_batch::Batch),
    Import(crate::database_import::Import),
}

impl Work {
    fn identity(&self) -> Result<String, StatusCode> {
        match self {
            // Preserve the existing journal identity for query writes.
            Self::Query(sql) => Ok(sql.clone()),
            Self::Cell(edit) => Ok(format!(
                "t4panel-cell-v1:{}",
                serde_json::to_string(edit).map_err(|_| StatusCode::BAD_REQUEST)?
            )),
            Self::Row(change) => Ok(format!(
                "t4panel-row-v1:{}",
                serde_json::to_string(change).map_err(|_| StatusCode::BAD_REQUEST)?
            )),
            Self::Batch(batch) => Ok(format!(
                "t4panel-batch-v1:{}",
                serde_json::to_string(batch).map_err(|_| StatusCode::BAD_REQUEST)?
            )),
            Self::Import(import) => Ok(format!(
                "t4panel-import-v1:{}:{}:{:x}",
                import.table.len(),
                import.table,
                Sha256::digest(import.sql.as_bytes())
            )),
        }
    }

    async fn execute(&self, db: &mut MySqlConnection) -> Option<u64> {
        match self {
            Self::Query(sql) => crate::database_query::write_query(db, sql)
                .await
                .ok()?
                .get("affectedRows")?
                .as_u64(),
            Self::Cell(edit) => crate::database_edit::apply(db, edit).await.ok(),
            Self::Row(change) => crate::database_rows::apply_tracked(db, change)
                .await
                .ok()
                .map(|()| 1),
            Self::Batch(batch) => crate::database_rows_batch::delete(db, batch)
                .await
                .ok()
                .map(|()| batch.rows.len() as u64),
            Self::Import(import) => crate::database_import::process(db, import)
                .await
                .ok()?
                .get("rows")?
                .as_u64(),
        }
    }
}

struct Job {
    bot: String,
    operation: String,
    work: Work,
    settings: MySqlConnectOptions,
    fence: Option<File>,
    _permit: tokio::sync::OwnedSemaphorePermit,
}

pub(crate) async fn submit(
    state: Arc<Access>,
    bot: String,
    headers: HeaderMap,
    snapshot: Arc<Snapshot>,
    operation: String,
    work: Work,
) -> Result<Value, StatusCode> {
    if !journal::valid_operation(&operation) {
        return Err(StatusCode::BAD_REQUEST);
    }
    let settings = snapshot
        .connections
        .get(&bot)
        .ok_or(StatusCode::NOT_FOUND)?
        .clone();
    if state.write_journal.is_none() {
        return Err(StatusCode::SERVICE_UNAVAILABLE);
    }
    let fence = crate::mutation_fence::acquire_authorized(&bot, &headers, &state.key, &state.zone)?;
    state.registry.ensure_write_snapshot(&snapshot, &fence)?;
    let permit = Arc::clone(&state.permits)
        .try_acquire_owned()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let job = Job {
        bot,
        operation,
        work,
        settings,
        fence,
        _permit: permit,
    };
    let (sender, receiver) = oneshot::channel();
    tokio::task::spawn_blocking(move || run(state, job, sender));
    tokio::time::timeout(Duration::from_secs(5), receiver)
        .await
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
}

fn run(state: Arc<Access>, job: Job, sender: oneshot::Sender<Result<Value, StatusCode>>) {
    let Job {
        bot,
        operation,
        work,
        settings,
        fence,
        _permit,
    } = job;
    let store = match &state.write_journal {
        Some(store) => store,
        None => {
            let _ = sender.send(Err(StatusCode::SERVICE_UNAVAILABLE));
            return;
        }
    };
    let identity = match work.identity() {
        Ok(identity) => identity,
        Err(status) => {
            let _ = sender.send(Err(status));
            return;
        }
    };
    let reservation = match store.reserve(&bot, &operation, &identity) {
        Ok(record) => record,
        Err(_) => {
            let _ = sender.send(Err(StatusCode::SERVICE_UNAVAILABLE));
            return;
        }
    };
    match reservation {
        journal::Reservation::Existing(record) => {
            let _ = sender.send(Ok(record.public()));
        }
        journal::Reservation::Conflict => {
            let _ = sender.send(Err(StatusCode::CONFLICT));
        }
        journal::Reservation::Full => {
            let _ = sender.send(Err(StatusCode::TOO_MANY_REQUESTS));
        }
        journal::Reservation::Fresh(record) => {
            let _ = sender.send(Ok(record.public()));
            let affected = execute(&settings, &work, fence.is_some());
            let _ = store.finish(&bot, &operation, affected);
        }
    }
    drop(fence);
}

fn execute(settings: &MySqlConnectOptions, work: &Work, fenced: bool) -> Option<u64> {
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .ok()?;
    runtime.block_on(async {
        let operation = async {
            let mut db = crate::database_scope::connect(settings).await.ok()?;
            work.execute(&mut db).await
        };
        if fenced {
            operation.await
        } else {
            tokio::time::timeout(Duration::from_secs(30), operation)
                .await
                .ok()
                .flatten()
        }
    })
}
