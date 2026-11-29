use serde::{Deserialize, Serialize};

#[derive(Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub(crate) struct Policy {
    pub blocked_paths: Vec<String>,
}

impl Policy {
    pub fn validate(&self) -> Result<(), &'static str> {
        if self.blocked_paths.len() > 128 {
            return Err("too many rules");
        }
        for path in &self.blocked_paths {
            if path.len() > 256
                || !path.starts_with('/')
                || path == "/"
                || path.ends_with('/')
                || path
                    .split('/')
                    .skip(1)
                    .any(|s| s.is_empty() || s == "." || s == "..")
                || !path
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || b"/-_.".contains(&c))
            {
                return Err("invalid blocked path");
            }
        }
        Ok(())
    }
    pub fn caddy_matchers(&self) -> Result<Vec<String>, &'static str> {
        self.validate()?;
        let mut paths = self.blocked_paths.clone();
        paths.sort();
        paths.dedup();
        Ok(paths
            .into_iter()
            .flat_map(|path| [path.clone(), format!("{path}/*")])
            .collect())
    }
}

pub(crate) fn routes() -> axum::routing::MethodRouter<std::sync::Arc<crate::service::FileAccess>> {
    axum::routing::post(preview)
}

pub(crate) async fn preview(
    axum::extract::State(state): axum::extract::State<std::sync::Arc<crate::service::FileAccess>>,
    axum::extract::Path(bot): axum::extract::Path<String>,
    headers: axum::http::HeaderMap,
    axum::Json(policy): axum::Json<Policy>,
) -> Result<axum::Json<serde_json::Value>, axum::http::StatusCode> {
    use axum::http::{StatusCode, header};
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .as_secs();
    if bot != crate::worktree::BOT
        || !crate::browser_grant::session_bot(token, &state.key, &state.zone, now, "zone")
            .is_some_and(|(subject, _)| subject == bot)
    {
        return Err(StatusCode::UNAUTHORIZED);
    }
    let paths = policy
        .caddy_matchers()
        .map_err(|_| StatusCode::BAD_REQUEST)?;
    Ok(axum::Json(
        serde_json::json!({"blockedMatchers": paths, "applied": false}),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_ambiguous_and_config_injection_paths() {
        for path in [
            "/",
            "/a/../b",
            "/a//b",
            "/a/*",
            "/a\nrespond 200",
            "/a%2fb",
            "foo",
            "/a/",
        ] {
            assert!(
                Policy {
                    blocked_paths: vec![path.into()]
                }
                .validate()
                .is_err(),
                "{path}"
            );
        }
        let policy = Policy {
            blocked_paths: vec!["/admin".into(), "/admin".into(), "/foo/bar".into()],
        };
        assert_eq!(
            policy.caddy_matchers().unwrap(),
            ["/admin", "/admin/*", "/foo/bar", "/foo/bar/*"]
        );
    }
}
