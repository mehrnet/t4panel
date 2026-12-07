//! Submit confirmed SQL writes once and retain their conservative outcomes.
use crate::{database::Access, database_query, database_write_journal as journal};
use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
};
use serde::Deserialize;
use serde_json::Value;
use sqlx::{Connection, MySqlConnection, mysql::MySqlConnectOptions};
use std::{fs::File, sync::Arc, time::Duration};
use tokio::sync::oneshot;

pub(crate) async fn capabilities(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    database_query::authorize(&headers, &state, &bot)?;
    let registry = state.registry.snapshot()?;
    if !registry.connections.contains_key(&bot) {
        return Err(StatusCode::NOT_FOUND);
    }
    Ok(Json(serde_json::json!({"botId": bot, "available":
        state.write_journal.is_some() && registry.editable_bots.contains(&bot)})))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub(crate) struct Request {
    operation_id: String,
    sql: String,
    confirm_write: bool,
}

struct Job {
    bot: String,
    operation: String,
    sql: String,
    settings: MySqlConnectOptions,
    fence: Option<File>,
    _permit: tokio::sync::OwnedSemaphorePermit,
}

pub(crate) async fn submit(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(request): Json<Request>,
) -> Result<(StatusCode, Json<Value>), StatusCode> {
    database_query::authorize(&headers, &state, &bot)?;
    if !journal::valid_operation(&request.operation_id) {
        return Err(StatusCode::BAD_REQUEST);
    }
    let query = database_query::Request {
        sql: request.sql,
        confirm_write: request.confirm_write,
    };
    let registry = state.registry.snapshot()?;
    let (sql, write) = database_query::query_for(&query, registry.editable_bots.contains(&bot))?;
    if !write {
        return Err(StatusCode::BAD_REQUEST);
    }
    let settings = registry
        .connections
        .get(&bot)
        .ok_or(StatusCode::NOT_FOUND)?
        .clone();
    if state.write_journal.is_none() {
        return Err(StatusCode::SERVICE_UNAVAILABLE);
    }
    let fence = crate::mutation_fence::acquire_authorized(&bot, &headers, &state.key, &state.zone)?;
    state.registry.ensure_write_snapshot(&registry, &fence)?;
    let permit = Arc::clone(&state.permits)
        .try_acquire_owned()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let (sender, receiver) = oneshot::channel();
    let job = Job {
        bot,
        operation: request.operation_id,
        sql,
        settings,
        fence,
        _permit: permit,
    };
    tokio::task::spawn_blocking(move || run(state, job, sender));
    let result = tokio::time::timeout(Duration::from_secs(5), receiver)
        .await
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)??;
    Ok((StatusCode::ACCEPTED, Json(result)))
}

fn run(state: Arc<Access>, job: Job, sender: oneshot::Sender<Result<Value, StatusCode>>) {
    let Job {
        bot,
        operation,
        sql,
        settings,
        fence,
        _permit,
    } = job;
    let result = reserve(&state, &bot, &operation, &sql);
    let record = match result {
        Ok(value) => value,
        Err(status) => {
            let _ = sender.send(Err(status));
            return;
        }
    };
    match record {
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
            let affected = execute(&settings, &sql, fence.is_some());
            if let Some(journal) = &state.write_journal {
                let _ = journal.finish(&bot, &operation, affected);
            }
        }
    }
    drop(fence);
}

fn reserve(
    state: &Access,
    bot: &str,
    operation: &str,
    sql: &str,
) -> Result<journal::Reservation, StatusCode> {
    let store = state
        .write_journal
        .as_ref()
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    store
        .reserve(bot, operation, sql)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)
}

fn execute(settings: &MySqlConnectOptions, sql: &str, fenced: bool) -> Option<u64> {
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .ok()?;
    runtime.block_on(async {
        let operation = async {
            let mut db = MySqlConnection::connect_with(settings).await.ok()?;
            database_query::write_query(&mut db, sql)
                .await
                .ok()?
                .get("affectedRows")?
                .as_u64()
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

pub(crate) async fn status(
    State(state): State<Arc<Access>>,
    Path((bot, operation)): Path<(String, String)>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    database_query::authorize(&headers, &state, &bot)?;
    if !journal::valid_operation(&operation) {
        return Err(StatusCode::BAD_REQUEST);
    }
    if !state.registry.snapshot()?.connections.contains_key(&bot) {
        return Err(StatusCode::NOT_FOUND);
    }
    let permit = Arc::clone(&state.journal_reads)
        .try_acquire_owned()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    tokio::task::spawn_blocking(move || {
        let _permit = permit;
        let store = state
            .write_journal
            .as_ref()
            .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
        store
            .read(&bot, &operation)
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
            .map(|record| Json(record.public()))
            .ok_or(StatusCode::NOT_FOUND)
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
}
