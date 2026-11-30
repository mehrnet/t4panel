use crate::service::FileAccess;
use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
};
use serde_json::{Value, json};
use std::{
    io::{Read, Seek, SeekFrom},
    os::unix::net::UnixStream,
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};

const LOG_LIMIT: u64 = 16 * 1024;
const SCHEDULER_STATUS: &str = "/run/t4panel-scheduler/8863203143.json";

fn scheduler_health(path: &str, now: u64) -> Value {
    let unknown = || json!({"health":"unknown"});
    let Ok(file) = std::fs::File::open(path) else {
        return unknown();
    };
    let mut bytes = Vec::new();
    if file.take(4097).read_to_end(&mut bytes).is_err() || bytes.len() > 4096 {
        return unknown();
    }
    let Ok(mut report) = serde_json::from_slice::<Value>(&bytes) else {
        return unknown();
    };
    let valid = report["bot"].as_str() == Some(crate::worktree::BOT)
        && report["observedAt"]
            .as_u64()
            .is_some_and(|time| time <= now && now - time <= 10)
        && report["running"].is_boolean();
    if !valid {
        return unknown();
    }
    report["health"] = json!("active");
    report
}

fn php_health(path: &str) -> &'static str {
    match UnixStream::connect(path) {
        Ok(_) => "reachable",
        Err(_) => "unknown",
    }
}

fn log_tail(tree: &std::fs::File) -> Option<String> {
    let mut file = crate::worktree_actions::open_file(tree, "error_log").ok()?;
    let len = file.metadata().ok()?.len();
    file.seek(SeekFrom::Start(len.saturating_sub(LOG_LIMIT)))
        .ok()?;
    let mut bytes = Vec::new();
    file.take(LOG_LIMIT).read_to_end(&mut bytes).ok()?;
    Some(String::from_utf8_lossy(&bytes).into_owned())
}

pub(crate) async fn read(
    State(access): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    if bot != crate::worktree::BOT
        || !crate::service::authorized(&headers, &access.zone, &access.key, &bot, "files")
    {
        return Err(StatusCode::UNAUTHORIZED);
    }
    tokio::task::spawn_blocking(move || {
        let tree = access.worktrees.open(crate::worktree::BOT).ok().flatten();
        let logs = tree.as_ref().and_then(log_tail);
        let time = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0, |d| d.as_secs());
        Json(
            json!({"php":{"health":php_health("/run/t4panel-8863203143/web.sock")},
            "webhook":{"health":"unknown"}, "scheduler":scheduler_health(SCHEDULER_STATUS, time),
            "logs":{"phpErrorTail":logs}}),
        )
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::net::UnixListener;
    #[test]
    fn reports_socket_connectivity_and_bounded_log() {
        let dir = std::env::temp_dir().join(format!("t4-status-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        let path = dir.join("web.sock");
        let _listener = UnixListener::bind(&path).unwrap();
        assert_eq!(php_health(path.to_str().unwrap()), "reachable");
        assert_eq!(php_health(dir.join("missing").to_str().unwrap()), "unknown");
        std::fs::write(dir.join("error_log"), vec![b'x'; 20000]).unwrap();
        assert_eq!(
            log_tail(&std::fs::File::open(&dir).unwrap()).unwrap().len(),
            LOG_LIMIT as usize
        );
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn scheduler_status_requires_fresh_matching_report() {
        let dir = std::env::temp_dir().join(format!("t4-scheduler-status-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        let path = dir.join("status.json");
        let filename = path.to_str().unwrap();
        assert_eq!(scheduler_health(filename, 100)["health"], "unknown");
        std::fs::write(
            &path,
            r#"{"bot":"8863203143","observedAt":95,"running":false}"#,
        )
        .unwrap();
        assert_eq!(scheduler_health(filename, 100)["health"], "active");
        assert_eq!(scheduler_health(filename, 106)["health"], "unknown");
        assert_eq!(scheduler_health(filename, 94)["health"], "unknown");
        std::fs::write(&path, r#"{"bot":"other","observedAt":100,"running":false}"#).unwrap();
        assert_eq!(scheduler_health(filename, 100)["health"], "unknown");
        std::fs::remove_dir_all(dir).unwrap();
    }
}
