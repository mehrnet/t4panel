//! Bot-scoped control for uncertain Telegram update executions.
use crate::service::FileAccess;
use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode, header},
    routing::get,
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    io::{Read, Write},
    os::unix::net::UnixStream,
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

const SOCKET: &str = "/run/t4panel-lifecycle/updates-control.sock";

pub(crate) fn routes() -> axum::Router<Arc<FileAccess>> {
    axum::Router::new()
        .route("/v1/php/{bot}/updates/uncertain", get(list).post(resolve))
        .route("/v1/php/{bot}/updates/status", get(status))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct Resolution {
    update_id: String,
    decision: String,
}

fn authorized(token: &str, bot: &str, zone: &str, key: &[u8; 32], now: u64) -> bool {
    crate::lifecycle::controls_available(bot)
        && crate::browser_grant::session_bot(token, key, zone, now, "zone")
            .is_some_and(|(subject, _)| subject == bot)
}

fn check(state: &FileAccess, bot: &str, headers: &HeaderMap) -> Result<(), StatusCode> {
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .as_secs();
    authorized(token, bot, &state.zone, &state.key, now)
        .then_some(())
        .ok_or(StatusCode::UNAUTHORIZED)
}

async fn list(
    State(state): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    check(&state, &bot, &headers)?;
    invoke(json!({"action":"list","botId":bot}), bot).await
}

async fn status(
    State(state): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    check(&state, &bot, &headers)?;
    invoke(json!({"action":"status","botId":bot}), bot).await
}

fn valid_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 19
        && (id == "0" || !id.starts_with('0'))
        && id.bytes().all(|byte| byte.is_ascii_digit())
        && id.parse::<i64>().is_ok()
}

async fn resolve(
    State(state): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(request): Json<Resolution>,
) -> Result<Json<Value>, StatusCode> {
    check(&state, &bot, &headers)?;
    if !valid_id(&request.update_id)
        || !matches!(request.decision.as_str(), "retry" | "acknowledge")
    {
        return Err(StatusCode::BAD_REQUEST);
    }
    let payload = json!({"action":request.decision,"botId":bot,"updateId":request.update_id});
    invoke(payload, bot).await
}

async fn invoke(request: Value, bot: String) -> Result<Json<Value>, StatusCode> {
    tokio::task::spawn_blocking(move || exchange(request, &bot))
        .await
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .map(Json)
}

fn exchange(request: Value, bot: &str) -> Result<Value, StatusCode> {
    let mut socket = UnixStream::connect(SOCKET).map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    socket
        .set_read_timeout(Some(Duration::from_secs(35)))
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let mut bytes = serde_json::to_vec(&request).map_err(|_| StatusCode::BAD_REQUEST)?;
    bytes.push(b'\n');
    socket
        .write_all(&bytes)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    socket
        .shutdown(std::net::Shutdown::Write)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let mut response = Vec::new();
    socket
        .take(8193)
        .read_to_end(&mut response)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    if response.len() > 8192 {
        return Err(StatusCode::BAD_GATEWAY);
    }
    let data: Value = serde_json::from_slice(&response).map_err(|_| StatusCode::BAD_GATEWAY)?;
    if data["ok"] != true || data["data"]["botId"].as_str() != Some(bot) {
        return Err(StatusCode::SERVICE_UNAVAILABLE);
    }
    Ok(data["data"].clone())
}

#[cfg(test)]
mod tests {
    use super::*;
    use hmac::{Hmac, Mac};
    use sha2::Sha256;

    #[test]
    fn update_controls_are_bot_scoped_and_ids_remain_exact() {
        let key = [29; 32];
        let claims = "zone:8863203143:pizza:3700:28900";
        let mut mac = Hmac::<Sha256>::new_from_slice(&key).unwrap();
        mac.update(claims.as_bytes());
        let token = format!("{claims}.{:x}", mac.finalize().into_bytes());
        assert!(authorized(&token, "8863203143", "pizza", &key, 100));
        assert!(!authorized(&token, "8973044179", "pizza", &key, 100));
        assert!(!authorized(&token, "8863203143", "pasta", &key, 100));
        assert!(!authorized(&token, "8863203143", "pizza", &key, 3700));
        assert!(valid_id("9223372036854775807"));
        assert!(!valid_id("9223372036854775808"));
        assert!(!valid_id("01"));
        assert!(!valid_id("-1"));
    }
}
