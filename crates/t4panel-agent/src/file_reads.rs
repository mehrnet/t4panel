//! Authenticated reads from a bot's live worktree.
use crate::service::{FileAccess, authorized};
use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
};
use serde_json::Value;
use std::sync::Arc;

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
    tokio::task::spawn_blocking(move || {
        if let Some(tree) = state.worktrees.open(&bot)? {
            return crate::worktree::read(&tree, path.as_deref());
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
