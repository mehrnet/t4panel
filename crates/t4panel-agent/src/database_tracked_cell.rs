//! Bot-scoped tracked inline cell edits.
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
    edit: crate::database_edit::Edit,
}

pub(crate) async fn submit(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(request): Json<Request>,
) -> Result<(StatusCode, Json<Value>), StatusCode> {
    database_query::authorize(&headers, &state, &bot)?;
    if !crate::database_edit::valid_edit(&request.edit) {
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
        Work::Cell(request.edit),
    )
    .await?;
    Ok((StatusCode::ACCEPTED, Json(result)))
}
