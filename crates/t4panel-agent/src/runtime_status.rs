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

fn scheduler_status_path(bot: &str) -> Option<std::path::PathBuf> {
    crate::bot_id::valid(bot)
        .then(|| std::path::Path::new("/run/t4panel-scheduler").join(format!("{bot}.json")))
}

fn php_socket_path(bot: &str) -> Option<std::path::PathBuf> {
    crate::bot_id::valid(bot)
        .then(|| std::path::Path::new("/run").join(format!("t4panel-{bot}/web.sock")))
}

fn lifecycle_status(path: &std::path::Path, bot: &str) -> Value {
    lifecycle_status_for_owner(path, bot, 0)
}

fn lifecycle_status_for_owner(path: &std::path::Path, bot: &str, owner: u32) -> Value {
    let controls = crate::lifecycle::controls_available(bot);
    let unknown = || json!({"state":"unknown","canChange":controls});
    match crate::lifecycle_state::read(path, bot, owner) {
        Ok(Some(state)) => {
            json!({"state":state.state,"updatedAt":state.updated_at,"canChange":controls})
        }
        Ok(None) | Err(_) => unknown(),
    }
}

fn scheduler_health(path: &std::path::Path, bot: &str, now: u64) -> Value {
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
    let valid = report["bot"].as_str() == Some(bot)
        && report["observedAt"]
            .as_u64()
            .is_some_and(|time| time <= now && now - time <= 10)
        && report["running"].is_boolean();
    if !valid {
        return unknown();
    }
    report["health"] = json!(if report["activity"].as_str() == Some("state_error") {
        "error"
    } else {
        "active"
    });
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
    if !crate::bot_id::valid(&bot)
        || !crate::service::authorized(&headers, &access.zone, &access.key, &bot, "files")
    {
        return Err(StatusCode::UNAUTHORIZED);
    }
    let webhook = if crate::lifecycle::authorize(&access, &bot, &headers).is_ok() {
        crate::runtime_webhook::observe(&bot).await
    } else {
        json!({"health":"unknown"})
    };
    tokio::task::spawn_blocking(move || {
        let tree = access.worktrees.open(&bot).ok().flatten();
        let logs = tree.as_ref().and_then(log_tail);
        let time = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0, |d| d.as_secs());
        let php = php_socket_path(&bot)
            .and_then(|path| path.to_str().map(str::to_owned))
            .map_or("unknown", |path| php_health(&path));
        let mut scheduler = scheduler_status_path(&bot)
            .map(|path| scheduler_health(&path, &bot, time))
            .unwrap_or_else(|| json!({"health":"unknown"}));
        scheduler["enabled"] = match crate::scheduler_config::enabled(
            std::path::Path::new("/etc/t4panel-scheduler/bots.json"),
            &bot,
        ) {
            Ok(enabled) => json!(enabled),
            Err(_) => Value::Null,
        };
        let lifecycle = lifecycle_status(
            &std::path::Path::new("/var/lib/t4panel-lifecycle").join(format!("{bot}.json")),
            &bot,
        );
        Json(json!({"botId":bot,"php":{"health":php},
            "lifecycle":lifecycle, "webhook":webhook, "scheduler":scheduler,
            "logs":{"phpErrorTail":logs}}))
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::MetadataExt;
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
        assert_eq!(
            scheduler_health(&path, "8863203143", 100)["health"],
            "unknown"
        );
        std::fs::write(
            &path,
            r#"{"bot":"8863203143","observedAt":95,"running":false}"#,
        )
        .unwrap();
        assert_eq!(
            scheduler_health(&path, "8863203143", 100)["health"],
            "active"
        );
        assert_eq!(
            scheduler_health(&path, "8973044179", 100)["health"],
            "unknown"
        );
        assert_eq!(
            scheduler_health(&path, "8863203143", 106)["health"],
            "unknown"
        );
        assert_eq!(
            scheduler_health(&path, "8863203143", 94)["health"],
            "unknown"
        );
        std::fs::write(
            &path,
            r#"{"bot":"8863203143","observedAt":100,"running":false,"activity":"state_error"}"#,
        )
        .unwrap();
        assert_eq!(
            scheduler_health(&path, "8863203143", 100)["health"],
            "error"
        );
        assert_eq!(
            scheduler_health(&path, "8863203143", 111)["health"],
            "unknown"
        );
        std::fs::write(&path, r#"{"bot":"other","observedAt":100,"running":false}"#).unwrap();
        assert_eq!(
            scheduler_health(&path, "8863203143", 100)["health"],
            "unknown"
        );
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn lifecycle_status_requires_a_matching_protected_state_file() {
        let dir = std::env::temp_dir().join(format!("t4-lifecycle-status-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        let path = dir.join("status.json");
        assert_eq!(lifecycle_status(&path, "8863203143")["state"], "unknown");
        let owner = std::fs::metadata(&dir).unwrap().uid();
        std::fs::write(
            &path,
            r#"{"schema":1,"botId":"8863203143","state":"stopped","updatedAt":100}"#,
        )
        .unwrap();
        assert_eq!(
            lifecycle_status_for_owner(&path, "8863203143", owner)["state"],
            "stopped"
        );
        assert_eq!(
            lifecycle_status_for_owner(&path, "8973044179", owner)["state"],
            "unknown"
        );
        std::fs::remove_file(&path).unwrap();
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn runtime_paths_are_scoped_to_valid_bot_ids() {
        assert_eq!(
            php_socket_path("8973044179").unwrap(),
            std::path::Path::new("/run/t4panel-8973044179/web.sock")
        );
        assert_eq!(
            scheduler_status_path("8973044179").unwrap(),
            std::path::Path::new("/run/t4panel-scheduler/8973044179.json")
        );
        assert!(php_socket_path("../8863203143").is_none());
        assert!(scheduler_status_path("not-a-bot").is_none());
    }
}
