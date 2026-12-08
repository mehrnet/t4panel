//! Bot-scoped tracked import of one compatible InnoDB table export.
use crate::{
    database::Access,
    database_import::{self, Import},
    database_query,
    database_tracked_run::{self, Work},
};
use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
};
use serde::Deserialize;
use serde_json::Value;
use std::sync::Arc;

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub(crate) struct Request {
    operation_id: String,
    table: String,
    sql: String,
    confirm_import: bool,
}

pub(crate) async fn submit(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(request): Json<Request>,
) -> Result<(StatusCode, Json<Value>), StatusCode> {
    database_query::authorize(&headers, &state, &bot)?;
    if !request.confirm_import {
        return Err(StatusCode::FORBIDDEN);
    }
    let import = Import {
        table: request.table,
        sql: request.sql,
        apply: true,
    };
    if !database_import::valid(&import) {
        return Err(StatusCode::BAD_REQUEST);
    }
    let registry = state.registry.snapshot()?;
    if !registry.editable_bots.contains(&bot) {
        return Err(StatusCode::FORBIDDEN);
    }
    let result = database_tracked_run::submit(
        state,
        bot,
        headers,
        registry,
        request.operation_id,
        Work::Import(import),
    )
    .await?;
    Ok((StatusCode::ACCEPTED, Json(result)))
}
