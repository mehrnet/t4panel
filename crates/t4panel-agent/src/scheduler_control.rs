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

pub(crate) fn routes() -> axum::Router<Arc<FileAccess>> {
    axum::Router::new()
        .route("/v1/php/{bot}/scheduler", axum::routing::put(change))
        .merge(crate::update_control::routes())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Change {
    enabled: bool,
}

async fn change(
    State(state): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(change): Json<Change>,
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
    if !authorized(token, &bot, &state.zone, &state.key, now) {
        return Err(StatusCode::UNAUTHORIZED);
    }

    tokio::task::spawn_blocking(move || exchange(&bot, change.enabled))
        .await
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .map(Json)
}

fn exchange(bot: &str, enabled: bool) -> Result<Value, StatusCode> {
    let mut socket = UnixStream::connect(SOCKET).map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    socket
        .set_read_timeout(Some(std::time::Duration::from_secs(35)))
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let action = if enabled {
        "scheduler-enable"
    } else {
        "scheduler-disable"
    };
    let mut request = serde_json::to_vec(&json!({"action":action,"botId":bot}))
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    request.push(b'\n');
    socket
        .write_all(&request)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    socket
        .shutdown(std::net::Shutdown::Write)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let mut bytes = Vec::new();
    socket
        .take(8193)
        .read_to_end(&mut bytes)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    if bytes.len() > 8192 {
        return Err(StatusCode::BAD_GATEWAY);
    }
    let response: Value = serde_json::from_slice(&bytes).map_err(|_| StatusCode::BAD_GATEWAY)?;
    if response["ok"] != true {
        return Err(match response["error"].as_str() {
            Some("scheduler_not_ready") => StatusCode::CONFLICT,
            _ => StatusCode::SERVICE_UNAVAILABLE,
        });
    }
    let data = &response["data"];
    if data["botId"].as_str() != Some(bot)
        || data["enabled"].as_bool() != Some(enabled)
        || data["pendingDrain"].as_bool().is_none()
        || data["applied"].as_bool().is_none()
    {
        return Err(StatusCode::BAD_GATEWAY);
    }
    Ok(data.clone())
}

fn authorized(token: &str, bot: &str, zone: &str, key: &[u8; 32], now: u64) -> bool {
    crate::lifecycle::controls_available(bot)
        && crate::browser_grant::session_bot(token, key, zone, now, "zone")
            .is_some_and(|(subject, _)| subject == bot)
}

#[cfg(test)]
mod tests {
    use super::*;
    use hmac::{Hmac, Mac};
    use sha2::Sha256;

    fn token(bot: &str, zone: &str, key: &[u8; 32]) -> String {
        let claims = format!("zone:{bot}:{zone}:3700:28900");
        let mut mac = Hmac::<Sha256>::new_from_slice(key).unwrap();
        mac.update(claims.as_bytes());
        format!("{claims}.{:x}", mac.finalize().into_bytes())
    }

    #[test]
    fn scheduler_changes_are_restricted_to_the_matching_test_bot_session() {
        let key = [29; 32];
        let grant = token("8863203143", "pizza", &key);
        assert!(authorized(&grant, "8863203143", "pizza", &key, 100));
        assert!(!authorized(&grant, "8973044179", "pizza", &key, 100));
        assert!(!authorized(&grant, "8863203143", "pasta", &key, 100));
        assert!(!authorized(&grant, "7654321098", "pizza", &key, 100));
    }
}
