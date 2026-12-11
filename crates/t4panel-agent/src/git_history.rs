//! Owner-scoped, bounded Git history reads through an isolated runtime identity.
use crate::service::FileAccess;
use axum::{
    Json,
    extract::{Path, Query, State},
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

const SOCKET: &str = "/run/t4panel-lifecycle/git-history.sock";
const MAX_RESPONSE: u64 = 131_072;
pub(crate) static PERMITS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(2);

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Parameters {
    cursor: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NoParameters {}

pub(crate) fn routes() -> axum::Router<Arc<FileAccess>> {
    axum::Router::new()
        .route("/v1/git/{bot}/history", get(list))
        .route("/v1/git/{bot}/changes", get(changes))
        .route(
            "/v1/git/{bot}/preview",
            axum::routing::post(crate::git_preview::preview)
                .layer(axum::extract::DefaultBodyLimit::max(12 * 1024)),
        )
}

fn authorized(token: &str, bot: &str, zone: &str, key: &[u8; 32], now: u64) -> bool {
    crate::bot_id::valid(bot)
        && crate::browser_grant::session_bot(token, key, zone, now, "zone")
            .is_some_and(|(subject, _)| subject == bot)
}

fn valid_cursor(cursor: &str) -> bool {
    let Some((hash, offset)) = cursor.split_once(':') else {
        return false;
    };
    matches!(hash.len(), 40 | 64)
        && hash
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
        && !offset.is_empty()
        && (offset == "0" || !offset.starts_with('0'))
        && offset.bytes().all(|byte| byte.is_ascii_digit())
        && offset.parse::<u32>().is_ok_and(|value| value <= 100_000)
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
    if !authorized(token, bot, &state.zone, &state.key, now) {
        return Err(StatusCode::UNAUTHORIZED);
    }
    Ok(())
}

async fn list(
    State(state): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    Query(parameters): Query<Parameters>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    authorize(&state, &bot, &headers)?;
    if parameters
        .cursor
        .as_deref()
        .is_some_and(|cursor| !valid_cursor(cursor))
    {
        return Err(StatusCode::BAD_REQUEST);
    }
    let permit = PERMITS
        .try_acquire()
        .map_err(|_| StatusCode::TOO_MANY_REQUESTS)?;
    tokio::task::spawn_blocking(move || {
        let _permit = permit;
        exchange(&bot, parameters.cursor, false)
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
    .map(Json)
}

async fn changes(
    State(state): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    Query(_parameters): Query<NoParameters>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    authorize(&state, &bot, &headers)?;
    let permit = PERMITS
        .try_acquire()
        .map_err(|_| StatusCode::TOO_MANY_REQUESTS)?;
    tokio::task::spawn_blocking(move || {
        let _permit = permit;
        exchange(&bot, None, true)
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
    .map(Json)
}

fn exchange(bot: &str, cursor: Option<String>, changes: bool) -> Result<Value, StatusCode> {
    let payload = if changes {
        json!({"botId":bot,"action":"changes"})
    } else {
        json!({"botId":bot,"cursor":cursor})
    };
    exchange_payload(bot, payload)
}

pub(crate) fn exchange_payload(bot: &str, payload: Value) -> Result<Value, StatusCode> {
    let mut socket = UnixStream::connect(SOCKET).map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    socket
        .set_read_timeout(Some(Duration::from_secs(20)))
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let mut request = serde_json::to_vec(&payload).map_err(|_| StatusCode::BAD_REQUEST)?;
    request.push(b'\n');
    socket
        .write_all(&request)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    socket
        .shutdown(std::net::Shutdown::Write)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let mut response = Vec::new();
    socket
        .take(MAX_RESPONSE + 1)
        .read_to_end(&mut response)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    if response.len() as u64 > MAX_RESPONSE {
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
    fn history_is_owner_scoped_and_cursor_is_bounded() {
        let key = [29; 32];
        let claims = "zone:8863203143:pizza:3700:28900";
        let mut mac = Hmac::<Sha256>::new_from_slice(&key).unwrap();
        mac.update(claims.as_bytes());
        let token = format!("{claims}.{:x}", mac.finalize().into_bytes());
        assert!(authorized(&token, "8863203143", "pizza", &key, 100));
        assert!(!authorized(&token, "8973044179", "pizza", &key, 100));
        assert!(!authorized(&token, "8863203143", "pasta", &key, 100));
        let claims = "zone:7654321098:pizza:3700:28900";
        let mut mac = Hmac::<Sha256>::new_from_slice(&key).unwrap();
        mac.update(claims.as_bytes());
        let third = format!("{claims}.{:x}", mac.finalize().into_bytes());
        assert!(authorized(&third, "7654321098", "pizza", &key, 100));
        assert!(!authorized(&third, "8863203143", "pizza", &key, 100));
        assert!(valid_cursor(&format!("{}:50", "a".repeat(40))));
        assert!(!valid_cursor(&format!("{}:100001", "a".repeat(40))));
        assert!(!valid_cursor(&format!("{}:01", "a".repeat(40))));
        assert!(!valid_cursor(&format!("{}:0", "A".repeat(40))));
    }
}
