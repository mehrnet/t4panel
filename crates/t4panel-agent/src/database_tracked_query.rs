//! Submit confirmed SQL writes once and retain their conservative outcomes.
use crate::{
    database::Access,
    database_query,
    database_tracked_run::{self, Work},
    database_write_journal as journal,
};
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, Path, State},
    http::{HeaderMap, StatusCode},
    routing::{get, post},
};
use serde::Deserialize;
use serde_json::Value;
use std::sync::Arc;

static HISTORY_PERMITS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(1);

pub(crate) fn routes(access: Arc<Access>) -> Router<Arc<Access>> {
    Router::new()
        .route("/v1/database/{bot}/writes", get(capabilities).post(submit))
        .route(
            "/v1/database/{bot}/writes/cell",
            post(crate::database_tracked_cell::submit),
        )
        .route(
            "/v1/database/{bot}/writes/row",
            post(crate::database_tracked_row::submit),
        )
        .route(
            "/v1/database/{bot}/writes/batch-delete",
            post(crate::database_tracked_batch::submit),
        )
        .route(
            "/v1/database/{bot}/writes/table-import",
            post(crate::database_tracked_import::submit)
                .layer(DefaultBodyLimit::max(17 * 1024 * 1024))
                .layer(axum::middleware::from_fn_with_state(
                    access,
                    crate::database_import_limit::limit,
                )),
        )
        .route("/v1/database/{bot}/writes/history", get(history))
        .route("/v1/database/{bot}/writes/{operation}", get(status))
}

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
    let available = state.write_journal.is_some() && registry.editable_bots.contains(&bot);
    Ok(Json(
        serde_json::json!({"botId": bot, "available": available, "cellAvailable": available,
            "batchAvailable": available, "importAvailable": available, "rowAvailable": available}),
    ))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub(crate) struct Request {
    operation_id: String,
    sql: String,
    confirm_write: bool,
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
    let result = database_tracked_run::submit(
        state,
        bot,
        headers,
        registry,
        request.operation_id,
        Work::Query(sql),
    )
    .await?;
    Ok((StatusCode::ACCEPTED, Json(result)))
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

async fn history(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    database_query::authorize(&headers, &state, &bot)?;
    if !state.registry.snapshot()?.connections.contains_key(&bot) {
        return Err(StatusCode::NOT_FOUND);
    }
    let permit = HISTORY_PERMITS
        .try_acquire()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    tokio::task::spawn_blocking(move || {
        let _permit = permit;
        let store = state
            .write_journal
            .as_ref()
            .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
        let ids = store
            .operation_ids(&bot)
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        Ok(Json(
            serde_json::json!({"botId":bot,"operationIds":ids,"limit":journal::MAX_PER_BOT}),
        ))
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
}
