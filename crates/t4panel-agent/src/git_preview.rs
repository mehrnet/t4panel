//! Bounded, owner-scoped inspection of a historical file; never restores it.
use crate::{git_history, service::FileAccess};
use axum::{
    Json,
    extract::{Path, Query, State},
    http::{HeaderMap, StatusCode},
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::sync::Arc;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Selection {
    commit: String,
    path: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct NoParameters {}

fn valid(selection: &Selection) -> bool {
    matches!(selection.commit.len(), 40 | 64)
        && selection
            .commit
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
        && !selection.path.is_empty()
        && selection.path.len() <= 4096
        && !selection.path.chars().any(char::is_control)
        && selection
            .path
            .split('/')
            .all(|part| !part.is_empty() && part != "." && part != "..")
}

pub(crate) async fn preview(
    State(state): State<Arc<FileAccess>>,
    Path(bot): Path<String>,
    Query(_parameters): Query<NoParameters>,
    headers: HeaderMap,
    Json(selection): Json<Selection>,
) -> Result<Json<Value>, StatusCode> {
    git_history::authorize(&state, &bot, &headers)?;
    if !valid(&selection) {
        return Err(StatusCode::BAD_REQUEST);
    }
    let permit = git_history::PERMITS
        .try_acquire()
        .map_err(|_| StatusCode::TOO_MANY_REQUESTS)?;
    tokio::task::spawn_blocking(move || {
        let _permit = permit;
        let payload = json!({"botId":bot,"action":"preview","commit":selection.commit,"path":selection.path});
        git_history::exchange_payload(&bot, payload)
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
    .map(Json)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn selections_are_exact_and_relative() {
        let selection = |commit: &str, path: &str| Selection {
            commit: commit.into(),
            path: path.into(),
        };
        let commit = "a".repeat(40);
        assert!(valid(&selection(&commit, "nested/تنظیمات.php")));
        for path in [
            "",
            "/etc/passwd",
            "../a",
            "a/../b",
            "a//b",
            "a/",
            "a\nb",
        ] {
            assert!(!valid(&selection(&commit, path)));
        }
        assert!(!valid(&selection(&"a".repeat(4097), "x")));
        assert!(!valid(&selection(&"A".repeat(40), "x")));
        assert!(!valid(&selection(&commit, &"x".repeat(4097))));
    }
}
