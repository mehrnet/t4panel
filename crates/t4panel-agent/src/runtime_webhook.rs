use serde::Deserialize;
use serde_json::{Value, json};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::io::{AsyncReadExt, AsyncWriteExt};

const SOCKET: &str = "/run/t4panel-webhook-observe.sock";
const MAX_REPLY: u64 = 1024;
const MAX_SAFE_INTEGER: u64 = 9_007_199_254_740_991;
static PERMITS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(2);
static WAITERS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(16);
static FIRST_BOT: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(1);
static SECOND_BOT: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(1);

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reply {
    ok: bool,
    data: Observation,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Observation {
    bot_id: String,
    url_state: String,
    pending_updates: u64,
}

fn validated(bytes: &[u8], bot: &str, now: u64) -> Option<Value> {
    let reply: Reply = serde_json::from_slice(bytes).ok()?;
    let data = reply.data;
    if !reply.ok
        || data.bot_id != bot
        || !matches!(data.url_state.as_str(), "matching" | "other" | "absent")
        || data.pending_updates > MAX_SAFE_INTEGER
    {
        return None;
    }
    Some(json!({"health":"unknown", "urlState":data.url_state,
        "pendingUpdates":data.pending_updates, "observedAt":now}))
}

async fn request(bot: &str) -> Option<Value> {
    let mut socket = tokio::net::UnixStream::connect(SOCKET).await.ok()?;
    let mut request = serde_json::to_vec(&json!({"botId":bot})).ok()?;
    request.push(b'\n');
    socket.write_all(&request).await.ok()?;
    socket.shutdown().await.ok()?;
    let mut bytes = Vec::new();
    socket
        .take(MAX_REPLY + 1)
        .read_to_end(&mut bytes)
        .await
        .ok()?;
    if bytes.len() as u64 > MAX_REPLY {
        return None;
    }
    let now = SystemTime::now().duration_since(UNIX_EPOCH).ok()?.as_secs();
    validated(&bytes, bot, now)
}

pub(crate) async fn observe(bot: &str) -> Value {
    let unknown = || json!({"health":"unknown"});
    let per_bot = match bot {
        "8863203143" => &FIRST_BOT,
        "8973044179" => &SECOND_BOT,
        _ => return unknown(),
    };
    let Ok(_waiter) = WAITERS.try_acquire() else {
        return unknown();
    };
    let observe = async {
        let _bot_permit = per_bot.acquire().await.ok()?;
        let _permit = PERMITS.acquire().await.ok()?;
        request(bot).await
    };
    tokio::time::timeout(Duration::from_secs(3), observe)
        .await
        .ok()
        .flatten()
        .unwrap_or_else(unknown)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn observation_never_exposes_unvalidated_data() {
        let valid = br#"{"ok":true,"data":{"botId":"8863203143","urlState":"matching","pendingUpdates":3}}"#;
        let report = validated(valid, "8863203143", 42).unwrap();
        assert_eq!(report["health"], "unknown");
        assert_eq!(report["pendingUpdates"], 3);
        assert_eq!(report["observedAt"], 42);
        assert!(validated(valid, "8973044179", 42).is_none());
        for bad in [
            r#"{"ok":true,"data":{"botId":"8863203143","urlState":"matching","pendingUpdates":-1}}"#,
            r#"{"ok":true,"data":{"botId":"8863203143","urlState":"healthy","pendingUpdates":0}}"#,
            r#"{"ok":true,"data":{"botId":"8863203143","urlState":"absent","pendingUpdates":9007199254740992}}"#,
            r#"{"ok":true,"data":{"botId":"8863203143","urlState":"absent","pendingUpdates":0,"url":"secret"}}"#,
            r#"{"ok":false,"data":{"botId":"8863203143","urlState":"absent","pendingUpdates":0}}"#,
        ] {
            assert!(validated(bad.as_bytes(), "8863203143", 42).is_none());
        }
    }
}
