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
pub(crate) struct Change {
    action: String,
}

pub(crate) fn authorize(
    state: &FileAccess,
    bot: &str,
    headers: &HeaderMap,
) -> Result<(), StatusCode> {
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .as_secs();
    if !owner_controls_bot(token, bot, &state.key, &state.zone, now) {
        return Err(StatusCode::UNAUTHORIZED);
    }
    Ok(())
}

fn owner_controls_bot(token: &str, bot: &str, key: &[u8; 32], zone: &str, now: u64) -> bool {
    CONTROLLED_BOTS.contains(&bot)
        && crate::browser_grant::session_bot(token, key, zone, now, "zone")
            .is_some_and(|(subject, _)| subject == bot)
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
        return Err(failure(StatusCode::BAD_REQUEST, "invalid_action"));
    }
    let action = change.action;
    let response = tokio::task::spawn_blocking(move || exchange(&action, &bot))
        .await
        .map_err(|_| failure(StatusCode::SERVICE_UNAVAILABLE, "lifecycle_unavailable"))??;
    Ok(Json(response))
}

fn failure(status: StatusCode, error: &'static str) -> (StatusCode, Json<Value>) {
    (status, Json(json!({"error":error})))
}

fn exchange(action: &str, bot: &str) -> Result<Value, (StatusCode, Json<Value>)> {
    let unavailable = || failure(StatusCode::SERVICE_UNAVAILABLE, "lifecycle_unavailable");
    let invalid = || failure(StatusCode::BAD_GATEWAY, "invalid_lifecycle_response");
    let mut socket = UnixStream::connect(SOCKET).map_err(|_| unavailable())?;
    socket
        .set_read_timeout(Some(std::time::Duration::from_secs(340)))
        .map_err(|_| unavailable())?;
    let mut request =
        serde_json::to_vec(&json!({"action":action,"botId":bot})).map_err(|_| unavailable())?;
    request.push(b'\n');
    socket.write_all(&request).map_err(|_| unavailable())?;
    socket
        .shutdown(std::net::Shutdown::Write)
        .map_err(|_| unavailable())?;
    let mut bytes = Vec::new();
    socket
        .take(8193)
        .read_to_end(&mut bytes)
        .map_err(|_| unavailable())?;
    if bytes.len() > 8192 {
        return Err(invalid());
    }
    let response: Value = serde_json::from_slice(&bytes).map_err(|_| invalid())?;
    if response["ok"] == true && response["data"]["botId"].as_str() == Some(bot) {
        return Ok(response["data"].clone());
    }
    match response["error"].as_str() {
        Some("bot_draining") => Err(failure(StatusCode::CONFLICT, "bot_draining")),
        _ => Err(failure(StatusCode::SERVICE_UNAVAILABLE, "lifecycle_failed")),
    }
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
    fn lifecycle_requires_matching_owner_session_and_test_bot() {
        let key = [12; 32];
        let first = token("8863203143", "pizza", &key);
        assert!(owner_controls_bot(&first, "8863203143", &key, "pizza", 100));
        assert!(!owner_controls_bot(
            &first,
            "8973044179",
            &key,
            "pizza",
            100
        ));
        assert!(!owner_controls_bot(
            &first,
            "7654321098",
            &key,
            "pizza",
            100
        ));
        assert!(!owner_controls_bot(
            &first,
            "8863203143",
            &key,
            "pasta",
            100
        ));
        assert!(!owner_controls_bot(
            &first,
            "8863203143",
            &key,
            "pizza",
            3700
        ));
        assert!(!owner_controls_bot(
            "invalid",
            "8863203143",
            &key,
            "pizza",
            100
        ));
    }
}
