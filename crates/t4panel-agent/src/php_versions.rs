use crate::service::FileAccess;
use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode, header},
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    process::Command,
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};

pub(crate) fn routes() -> axum::routing::MethodRouter<Arc<FileAccess>> {
    axum::routing::get(read).put(change)
}
fn authorize(state: &FileAccess, bot: &str, headers: &HeaderMap) -> Result<(), StatusCode> {
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .as_secs();
    let allowed = if crate::shared_php::enabled()? {
        crate::lifecycle::controls_available(bot)
    } else {
        bot == crate::worktree::BOT
    };
    if !allowed
        || !crate::browser_grant::session_bot(token, &state.key, &state.zone, now, "zone")
            .is_some_and(|(subject, _)| subject == bot)
    {
        return Err(StatusCode::UNAUTHORIZED);
    }
    Ok(())
}
fn installed() -> Vec<Value> {
    ["7.4", "8.1", "8.2", "8.3", "8.4", "8.5", "8.6"]
        .into_iter()
        .filter_map(|version| {
            let (cli, fpm) = if version == "8.2" {
                (
                    format!("/usr/bin/php{version}"),
                    format!("/usr/sbin/php-fpm{version}"),
                )
            } else {
                (
                    format!("/opt/t4panel/php/{version}/usr/bin/php{version}"),
                    format!("/opt/t4panel/php/{version}/usr/sbin/php-fpm{version}"),
                )
            };
            if !std::path::Path::new(&fpm).is_file() {
                return None;
            }
            let full = probe(&cli)?;
            Some(json!({"version":version,"fullVersion":full}))
        })
        .collect()
}

fn probe(cli: &str) -> Option<String> {
    let mut command = if std::env::var_os("T4PANEL_AGENT_FILE_OWNER_CAPABILITY").is_some() {
        let mut command = Command::new("/usr/bin/setpriv");
        command.args([
            "--no-new-privs",
            "--inh-caps=-all",
            "--ambient-caps=-all",
            cli,
        ]);
        command
    } else {
        Command::new(cli)
    };
    let result = command
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .current_dir("/")
        .args(["-n", "-r", "echo PHP_VERSION;"])
        .output()
        .ok()?;
    if !result.status.success() {
        return None;
    }
    String::from_utf8(result.stdout).ok()
}
pub(crate) async fn read(
    State(state): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    authorize(&state, &bot, &headers)?;
    tokio::task::spawn_blocking(move || {
        if crate::shared_php::enabled()? {
            let current = crate::shared_php::exchange(&bot, None)?;
            return Ok(Json(json!({"current":current,"installed":installed()})));
        }
        let raw = std::fs::read_to_string("/etc/t4panel-pizza-pilot/php-version.env")
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        let current = raw
            .lines()
            .find_map(|line| line.strip_prefix("T4PANEL_PHP_VERSION="))
            .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
        Ok(Json(json!({"current":current,"installed":installed()})))
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Change {
    version: String,
}
pub(crate) async fn change(
    State(state): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(change): Json<Change>,
) -> Result<Json<Value>, StatusCode> {
    authorize(&state, &bot, &headers)?;
    if !matches!(
        change.version.as_str(),
        "7.4" | "8.1" | "8.2" | "8.3" | "8.4" | "8.5" | "8.6"
    ) {
        return Err(StatusCode::BAD_REQUEST);
    }
    tokio::task::spawn_blocking(move || {
        let _fence =
            crate::mutation_fence::acquire_authorized(&bot, &headers, &state.key, &state.zone)?;
        if crate::shared_php::enabled()? {
            let version = crate::shared_php::exchange(&bot, Some(&change.version))?;
            return Ok(Json(json!({"ok":true,"version":version})));
        }
        use std::io::{Read, Write};
        use std::os::unix::net::UnixStream;
        let mut socket = UnixStream::connect("/run/t4panel-8863203143-php-control.sock")
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        socket
            .set_read_timeout(Some(std::time::Duration::from_secs(100)))
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        socket
            .write_all(format!("{}\n", change.version).as_bytes())
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        let mut response = String::new();
        socket
            .take(32)
            .read_to_string(&mut response)
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        match response.as_str() {
            "ok\n" => {}
            "unavailable\n" => return Err(StatusCode::UNPROCESSABLE_ENTITY),
            "busy\n" => return Err(StatusCode::CONFLICT),
            _ => return Err(StatusCode::SERVICE_UNAVAILABLE),
        }
        Ok(Json(json!({"ok":true,"version":change.version})))
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
}
