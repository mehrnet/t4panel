//! Authenticated capability checks for gated recovery operations.
use axum::{
    Json, Router,
    extract::State,
    http::{HeaderMap, StatusCode},
    routing::get,
};
use serde_json::Value;
use std::sync::Arc;

pub(crate) fn routes(token: String) -> Router {
    Router::new()
        .route("/v1/capabilities", get(crate::service::get_capabilities))
        .route("/v1/capabilities/session-transfer-fence", get(session))
        .route("/v1/capabilities/journal-import-fence", get(journal_import))
        .with_state(Arc::<str>::from(token))
}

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
