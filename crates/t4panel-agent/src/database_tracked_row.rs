//! Bot-scoped tracked single-row inserts and deletes.
use crate::{
    database::Access,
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
    confirm_write: bool,
    change: crate::database_rows::Change,
}

pub(crate) async fn submit(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(request): Json<Request>,
) -> Result<(StatusCode, Json<Value>), StatusCode> {
    database_query::authorize(&headers, &state, &bot)?;
    if !request.confirm_write {
        return Err(StatusCode::FORBIDDEN);
    }
    if !crate::database_rows::valid(&request.change) {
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
        Work::Row(request.change),
    )
    .await?;
    Ok((StatusCode::ACCEPTED, Json(result)))
}
