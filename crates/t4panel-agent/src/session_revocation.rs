//! Optional owner-triggered, bot-scoped session revocation.
use axum::{
    Json,
    extract::State,
    http::{HeaderMap, StatusCode, header},
};
use serde_json::{Value, json};
use std::{
    path::Path,
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};

pub(crate) fn allowed(bot: &str, deadline: u64) -> bool {
    match std::env::var_os("T4PANEL_AGENT_REVOCATION_ROOT") {
        None => true,
        Some(root) => crate::session_revocation_store::allowed(Path::new(&root), bot, deadline)
            .unwrap_or(false),
    }
}

pub(crate) async fn observe(bot: &str, deadline: u64) -> Result<bool, StatusCode> {
    let Some(root) = std::env::var_os("T4PANEL_AGENT_REVOCATION_ROOT") else {
        return Ok(true);
    };
    let bot = bot.to_owned();
    tokio::task::spawn_blocking(move || {
        crate::session_revocation_store::observe(Path::new(&root), &bot, deadline)
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)
}

pub(crate) async fn revoke(
    State(config): State<Arc<(String, [u8; 32])>>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .as_secs();
    let (bot, deadline) =
        crate::browser_grant::session_bot(token, &config.1, &config.0, now, "zone")
            .ok_or(StatusCode::UNAUTHORIZED)?;
    let bot = bot.to_owned();
    let root =
        std::env::var_os("T4PANEL_AGENT_REVOCATION_ROOT").ok_or(StatusCode::NOT_IMPLEMENTED)?;
    let result = tokio::task::spawn_blocking(move || {
        let current = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(std::io::Error::other)?
            .as_secs();
        crate::session_revocation_store::revoke(Path::new(&root), &bot, current, deadline)
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    if !result {
        return Err(StatusCode::UNAUTHORIZED);
    }
    Ok(Json(json!({"ok": true})))
}
