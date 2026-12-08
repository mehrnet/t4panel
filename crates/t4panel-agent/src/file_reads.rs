//! Authenticated reads from a bot's live worktree.
use crate::service::{FileAccess, authorized};
use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode, header},
};
use serde_json::{Value, json};
use std::{sync::Arc, time::UNIX_EPOCH};

pub(crate) async fn list(
    State(state): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    read(state, bot, None, headers).await
}

pub(crate) async fn preview(
    State(state): State<Arc<FileAccess>>,
    Path((bot, path)): Path<(String, String)>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    read(state, bot, Some(path), headers).await
}

async fn read(
    state: Arc<FileAccess>,
    bot: String,
    path: Option<String>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    if !authorized(&headers, &state.zone, &state.key, &bot, "files") {
        return Err(StatusCode::UNAUTHORIZED);
    }
    let owner = owner_session(&headers, &state, &bot);
    tokio::task::spawn_blocking(move || {
        if let Some(tree) = state.worktrees.open(&bot)? {
            let mut result = crate::worktree::read(&tree, path.as_deref())?;
            let staging_ready = owner && state.worktrees.staging_ready(&tree).is_ok();
            if path.is_some() {
                result["editable"] = json!(staging_ready && result["editable"] == true);
                result["editingUnavailable"] = json!(owner && !staging_ready);
            } else {
                result["writable"] = json!(staging_ready);
            }
            return Ok(result);
        }
        if state.worktrees.configured() {
            return Err(std::io::ErrorKind::NotFound.into());
        }
        match path {
            Some(path) => {
                let mut preview = crate::files::preview(&state.root, &bot, &path)?;
                if let Some(edits) = &state.edits {
                    edits.apply(&bot, &path, &mut preview)?;
                }
                if !owner {
                    preview["editable"] = json!(false);
                }
                Ok(preview)
            }
            None => crate::files::listing(&state.root, &bot, state.edits.as_ref()),
        }
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
    .map(Json)
    .map_err(|_| StatusCode::NOT_FOUND)
}

fn owner_session(headers: &HeaderMap, state: &FileAccess, bot: &str) -> bool {
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "));
    let now = std::time::SystemTime::now().duration_since(UNIX_EPOCH);
    matches!((token, now), (Some(token), Ok(now))
        if crate::browser_grant::session_bot(token, &state.key, &state.zone, now.as_secs(), "zone")
            .is_some_and(|(subject, _)| subject == bot))
}
