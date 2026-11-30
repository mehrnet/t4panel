use crate::service::FileAccess;
use axum::{
    body::Body,
    extract::{Path, State},
    http::{HeaderMap, StatusCode, header},
    response::Response,
};
use std::{io::Read, sync::Arc};

pub(crate) fn routes() -> axum::routing::MethodRouter<Arc<FileAccess>> {
    axum::routing::get(download)
}

pub(crate) async fn download(
    State(state): State<Arc<FileAccess>>,
    Path((bot, path)): Path<(String, String)>,
    headers: HeaderMap,
) -> Result<Response, StatusCode> {
    if !crate::service::authorized(&headers, &state.zone, &state.key, &bot, "files") {
        return Err(StatusCode::UNAUTHORIZED);
    }
    let data = tokio::task::spawn_blocking(move || {
        let root = state
            .worktrees
            .open(&bot)
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
            .ok_or(StatusCode::NOT_FOUND)?;
        let (parent, name) =
            crate::worktree_actions::parent(&root, &path).map_err(|_| StatusCode::NOT_FOUND)?;
        let file =
            crate::worktree_actions::open_file(&parent, name).map_err(|_| StatusCode::NOT_FOUND)?;
        if file
            .metadata()
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
            .len()
            > 10 * 1024 * 1024
        {
            return Err(StatusCode::PAYLOAD_TOO_LARGE);
        }
        let mut data = Vec::new();
        file.take(10 * 1024 * 1024 + 1)
            .read_to_end(&mut data)
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        if data.len() > 10 * 1024 * 1024 {
            return Err(StatusCode::PAYLOAD_TOO_LARGE);
        }
        Ok(data)
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)??;
    Response::builder()
        .header(header::CONTENT_TYPE, "application/octet-stream")
        .header(header::CONTENT_DISPOSITION, "attachment; filename=download")
        .header(header::CACHE_CONTROL, "no-store")
        .header("X-Content-Type-Options", "nosniff")
        .body(Body::from(data))
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)
}
