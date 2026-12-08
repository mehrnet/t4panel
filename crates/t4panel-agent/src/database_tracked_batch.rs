//! Bot-scoped tracked transactional batch deletion.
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
    confirm_delete: bool,
    batch: crate::database_rows_batch::Batch,
}

pub(crate) async fn submit(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(request): Json<Request>,
) -> Result<(StatusCode, Json<Value>), StatusCode> {
    database_query::authorize(&headers, &state, &bot)?;
    if !request.confirm_delete {
        return Err(StatusCode::FORBIDDEN);
    }
    if !crate::database_rows_batch::valid_batch(&request.batch) {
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
        Work::Batch(request.batch),
    )
    .await?;
    Ok((StatusCode::ACCEPTED, Json(result)))
}
