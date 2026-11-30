use crate::service::FileAccess;
use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode, header},
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    io::{Read, Write},
    os::unix::net::UnixStream,
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};

const SOCKET: &str = "/run/t4panel-lifecycle/control.sock";
const CONTROLLED_BOTS: &[&str] = &["8863203143", "8973044179"];

pub(crate) fn controls_available(bot: &str) -> bool {
    CONTROLLED_BOTS.contains(&bot)
}

pub(crate) fn routes() -> axum::routing::MethodRouter<Arc<FileAccess>> {
    axum::routing::put(change)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Change {
    action: String,
}

fn authorize(state: &FileAccess, bot: &str, headers: &HeaderMap) -> Result<(), StatusCode> {
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .as_secs();
    if !CONTROLLED_BOTS.contains(&bot)
        || !crate::browser_grant::session_bot(token, &state.key, &state.zone, now, "zone")
            .is_some_and(|(subject, _)| subject == bot)
    {
        return Err(StatusCode::UNAUTHORIZED);
    }
    Ok(())
}

pub(crate) async fn change(
    State(state): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(change): Json<Change>,
) -> Result<Json<Value>, (StatusCode, Json<Value>)> {
    authorize(&state, &bot, &headers)
        .map_err(|status| (status, Json(json!({"error":"unauthorized"}))))?;
    if !matches!(change.action.as_str(), "start" | "stop") {
        return Err((
            StatusCode::BAD_REQUEST,
            Json(json!({"error":"invalid_action"})),
        ));
    }
    tokio::task::spawn_blocking(move || {
        let mut socket = UnixStream::connect(SOCKET).map_err(|_| {
            (
                StatusCode::SERVICE_UNAVAILABLE,
                Json(json!({"error":"lifecycle_unavailable"})),
            )
        })?;
        socket
            .set_read_timeout(Some(std::time::Duration::from_secs(340)))
            .map_err(|_| {
                (
                    StatusCode::SERVICE_UNAVAILABLE,
                    Json(json!({"error":"lifecycle_unavailable"})),
                )
            })?;
        socket
            .write_all(
                format!(
                    "{{\"action\":\"{}\",\"botId\":\"{}\"}}\n",
                    change.action, bot
                )
                .as_bytes(),
            )
            .map_err(|_| {
                (
                    StatusCode::SERVICE_UNAVAILABLE,
                    Json(json!({"error":"lifecycle_unavailable"})),
                )
            })?;
        socket.shutdown(std::net::Shutdown::Write).map_err(|_| {
            (
                StatusCode::SERVICE_UNAVAILABLE,
                Json(json!({"error":"lifecycle_unavailable"})),
            )
        })?;
        let mut bytes = Vec::new();
        socket.take(8193).read_to_end(&mut bytes).map_err(|_| {
            (
                StatusCode::SERVICE_UNAVAILABLE,
                Json(json!({"error":"lifecycle_unavailable"})),
            )
        })?;
        if bytes.len() > 8192 {
            return Err((
                StatusCode::BAD_GATEWAY,
                Json(json!({"error":"invalid_lifecycle_response"})),
            ));
        }
        let response: Value = serde_json::from_slice(&bytes).map_err(|_| {
            (
                StatusCode::BAD_GATEWAY,
                Json(json!({"error":"invalid_lifecycle_response"})),
            )
        })?;
        if response["ok"] == true && response["data"]["botId"].as_str() == Some(bot.as_str()) {
            return Ok(Json(response["data"].clone()));
        }
        let status = if response["error"] == "bot_draining" {
            StatusCode::CONFLICT
        } else {
            StatusCode::SERVICE_UNAVAILABLE
        };
        Err((
            status,
            Json(json!({"error":response["error"].as_str().unwrap_or("lifecycle_failed")})),
        ))
    })
    .await
    .map_err(|_| {
        (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(json!({"error":"lifecycle_unavailable"})),
        )
    })?
}
