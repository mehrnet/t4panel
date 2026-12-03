use serde::{Deserialize, Serialize};

#[derive(Debug, Default, Deserialize, Serialize, PartialEq, Eq)]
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
    pub fn normalize(&mut self) {
        self.blocked_paths.sort();
        self.blocked_paths.dedup();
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

pub(crate) fn routes() -> axum::Router<std::sync::Arc<crate::service::FileAccess>> {
    axum::Router::new()
        .route(
            "/v1/router/{bot}/preview",
            axum::routing::post(preview).layer(axum::extract::DefaultBodyLimit::max(64 * 1024)),
        )
        .route(
            "/v1/router/{bot}/policy",
            axum::routing::get(read)
                .put(save)
                .layer(axum::extract::DefaultBodyLimit::max(64 * 1024)),
        )
}
pub(crate) fn store_from_env() -> std::io::Result<Option<crate::router_policy_store::Store>> {
    std::env::var_os("T4PANEL_AGENT_ROUTER_POLICY_ROOT")
        .map(|path| crate::router_policy_store::Store::new(path.into()))
        .transpose()
}

pub(crate) async fn preview(
    axum::extract::State(state): axum::extract::State<std::sync::Arc<crate::service::FileAccess>>,
    axum::extract::Path(bot): axum::extract::Path<String>,
    headers: axum::http::HeaderMap,
    axum::Json(policy): axum::Json<Policy>,
) -> Result<axum::Json<serde_json::Value>, axum::http::StatusCode> {
    use axum::http::StatusCode;
    authorize(&state, &bot, &headers)?;
    let paths = policy
        .caddy_matchers()
        .map_err(|_| StatusCode::BAD_REQUEST)?;
    Ok(axum::Json(
        serde_json::json!({"blockedMatchers": paths, "applied": false}),
    ))
}

pub(crate) async fn read(
    axum::extract::State(state): axum::extract::State<std::sync::Arc<crate::service::FileAccess>>,
    axum::extract::Path(bot): axum::extract::Path<String>,
    headers: axum::http::HeaderMap,
) -> Result<(axum::http::HeaderMap, axum::Json<serde_json::Value>), axum::http::StatusCode> {
    use axum::http::{HeaderMap, HeaderValue, StatusCode, header};
    authorize(&state, &bot, &headers)?;
    let store = state
        .router_policies
        .as_ref()
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let record = store
        .read(&bot)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let mut response_headers = HeaderMap::new();
    response_headers.insert(
        header::ETAG,
        HeaderValue::from_str(&format!("\"{}\"", record.revision))
            .map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)?,
    );
    policy_response(record, &bot, response_headers)
}

pub(crate) async fn save(
    axum::extract::State(state): axum::extract::State<std::sync::Arc<crate::service::FileAccess>>,
    axum::extract::Path(bot): axum::extract::Path<String>,
    headers: axum::http::HeaderMap,
    axum::Json(mut policy): axum::Json<Policy>,
) -> Result<(axum::http::HeaderMap, axum::Json<serde_json::Value>), axum::http::StatusCode> {
    use axum::http::{HeaderMap, HeaderValue, StatusCode, header};
    authorize(&state, &bot, &headers)?;
    let _fence =
        crate::mutation_fence::acquire_authorized(&bot, &headers, &state.key, &state.zone)?;
    policy.validate().map_err(|_| StatusCode::BAD_REQUEST)?;
    policy.normalize();
    let expected = headers
        .get(header::IF_MATCH)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix('"'))
        .and_then(|value| value.strip_suffix('"'))
        .ok_or(StatusCode::PRECONDITION_REQUIRED)?;
    let store = state
        .router_policies
        .as_ref()
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let record = store
        .save(&bot, expected, &policy)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .ok_or(StatusCode::CONFLICT)?;
    let mut response_headers = HeaderMap::new();
    response_headers.insert(
        header::ETAG,
        HeaderValue::from_str(&format!("\"{}\"", record.revision))
            .map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)?,
    );
    policy_response(record, &bot, response_headers)
}

fn policy_response(
    record: crate::router_policy_store::Record,
    bot: &str,
    headers: axum::http::HeaderMap,
) -> Result<(axum::http::HeaderMap, axum::Json<serde_json::Value>), axum::http::StatusCode> {
    let applied = crate::router_apply_status::is_applied(bot, &record.revision)
        .map_err(|_| axum::http::StatusCode::SERVICE_UNAVAILABLE)?;
    Ok((
        headers,
        axum::Json(serde_json::json!({
            "blocked_paths": record.policy.blocked_paths,
            "revision": record.revision,
            "applied": applied,
        })),
    ))
}

fn authorize(
    state: &crate::service::FileAccess,
    bot: &str,
    headers: &axum::http::HeaderMap,
) -> Result<(), axum::http::StatusCode> {
    use axum::http::{StatusCode, header};
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .as_secs();
    if !crate::bot_id::valid(bot)
        || !crate::browser_grant::session_bot(token, &state.key, &state.zone, now, "zone")
            .is_some_and(|(subject, _)| subject == bot)
    {
        return Err(StatusCode::UNAUTHORIZED);
    }
    Ok(())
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
