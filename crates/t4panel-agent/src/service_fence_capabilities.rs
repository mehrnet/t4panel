//! Authenticated capability checks for gated recovery operations.
use axum::{
    Json,
    extract::State,
    http::{HeaderMap, StatusCode},
};
use serde_json::Value;
use std::sync::Arc;

pub(crate) async fn session(
    state: State<Arc<str>>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    let _ = crate::service::get_capabilities(state, headers).await?;
    Ok(Json(
        serde_json::json!({"version": 1, "sessionGateRecheck": true}),
    ))
}

pub(crate) async fn journal_import(
    state: State<Arc<str>>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    let _ = crate::service::get_capabilities(state, headers).await?;
    Ok(Json(
        serde_json::json!({"version": 1, "botJournalImportFence": true}),
    ))
}
