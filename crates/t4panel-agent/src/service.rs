use axum::{
    Json, Router,
    body::Bytes,
    extract::DefaultBodyLimit,
    extract::{Path, State},
    http::{HeaderMap, StatusCode, header},
    routing::{get, post},
};
use serde_json::Value;
use std::{net::SocketAddr, sync::Arc};
use subtle::ConstantTimeEq;
pub fn capabilities() -> Value {
    serde_json::json!({"version": 1, "kind": "capabilities", "readOnly": true})
}
pub fn serve() -> Result<(), Box<dyn std::error::Error>> {
    let addr: SocketAddr = std::env::var("T4PANEL_AGENT_LISTEN")
        .unwrap_or_else(|_| "127.0.0.1:7310".into())
        .parse()?;
    if !addr.ip().is_loopback() {
        return Err("agent must listen on loopback".into());
    }
    let token = std::env::var("T4PANEL_AGENT_TOKEN")?;
    if token.len() != 64 || !token.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return Err("T4PANEL_AGENT_TOKEN must be 64 hex characters".into());
    }
    let mut app = Router::new()
        .route("/v1/capabilities", get(get_capabilities))
        .route(
            "/v1/capabilities/session-transfer-fence",
            get(get_session_fence),
        )
        .with_state(Arc::<str>::from(token));
    match (
        std::env::var_os("T4PANEL_AGENT_ZONE"),
        std::env::var_os("T4PANEL_AGENT_GRANT_KEY"),
    ) {
        (Some(zone), Some(key)) => {
            let zone = zone.into_string().map_err(|_| "Invalid agent zone")?;
            let key = key
                .to_str()
                .and_then(crate::read_grant::decode_hex)
                .ok_or("Invalid agent grant key")?;
            app = app.merge(session_routes(zone.clone(), key));
            let raw = std::env::var_os("T4PANEL_AGENT_DATABASES");
            let registry = std::env::var_os("T4PANEL_AGENT_DATABASE_REGISTRY");
            if raw.is_some() || registry.is_some() {
                app = app.merge(crate::database::routes(
                    zone.clone(),
                    key,
                    raw.as_deref()
                        .map(|value| value.to_str().ok_or("Invalid database settings"))
                        .transpose()?,
                    registry.as_deref().map(std::path::Path::new),
                )?);
            }
            if let Some(root) = std::env::var_os("T4PANEL_AGENT_FILE_ROOT") {
                app = app.merge(file_routes(zone, key, std::fs::File::open(root)?)?);
            }
        }
        (None, None) => {}
        _ => return Err("Agent zone and grant key must be configured together".into()),
    }
    listen(addr, app).map_err(Into::into)
}

fn session_routes(zone: String, key: [u8; 32]) -> Router {
    Router::new()
        .route("/v1/read-access/{bot}/{view}", get(check_read))
        .route("/v1/session/refresh", post(crate::browser_grant::refresh))
        .route(
            "/v1/session/revoke",
            post(crate::session_revocation::revoke),
        )
        .with_state(Arc::new((zone, key)))
}

fn listen(addr: SocketAddr, app: Router) -> std::io::Result<()> {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?
        .block_on(async {
            let listener = tokio::net::TcpListener::bind(addr).await?;
            axum::serve(
                listener,
                app.layer(axum::middleware::from_fn(crate::audit::record)),
            )
            .await
        })
}
async fn get_capabilities(
    State(token): State<Arc<str>>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    let supplied = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.as_bytes().strip_prefix(b"Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    if !bool::from(supplied.ct_eq(token.as_bytes())) {
        return Err(StatusCode::UNAUTHORIZED);
    }
    Ok(Json(capabilities()))
}

async fn get_session_fence(
    state: State<Arc<str>>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    let _ = get_capabilities(state, headers).await?;
    Ok(Json(
        serde_json::json!({"version": 1, "sessionGateRecheck": true}),
    ))
}
async fn check_read(
    State(config): State<Arc<(String, [u8; 32])>>,
    Path((bot, view)): Path<(String, String)>,
    headers: HeaderMap,
) -> StatusCode {
    if authorized(&headers, &config.0, &config.1, &bot, &view) {
        StatusCode::NO_CONTENT
    } else {
        StatusCode::UNAUTHORIZED
    }
}
pub(crate) fn authorized(
    headers: &HeaderMap,
    zone: &str,
    key: &[u8; 32],
    bot: &str,
    view: &str,
) -> bool {
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "));
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH);
    matches!((token, now), (Some(token), Ok(now))
        if crate::read_grant::permits(token, key, bot, zone, view, now.as_secs())
           || (matches!(view, "files" | "database") &&
               crate::browser_grant::session_bot(token, key, zone, now.as_secs(), "zone")
                   .is_some_and(|(subject, _)| subject == bot)))
}
pub(crate) struct FileAccess {
    pub(crate) zone: String,
    pub(crate) key: [u8; 32],
    pub(crate) root: std::fs::File,
    pub(crate) edits: Option<crate::file_edits::Edits>,
    pub(crate) worktrees: crate::worktree_registry::Registry,
    pub(crate) router_policies: Option<crate::router_policy_store::Store>,
}
fn file_routes(zone: String, key: [u8; 32], root: std::fs::File) -> std::io::Result<Router> {
    let worktrees = crate::worktree_registry::from_env()?;
    let edits = std::env::var_os("T4PANEL_AGENT_EDIT_ROOT")
        .map(|path| crate::file_edits::Edits::new(path.into()));
    Ok(Router::new()
        .route(
            "/v1/files/{bot}",
            get(crate::file_reads::list).post(crate::worktree_actions::handle),
        )
        .route(
            "/v1/files/{bot}/{*path}",
            get(crate::file_reads::preview).put(save_file),
        )
        .route("/v1/download/{bot}/{*path}", crate::file_download::routes())
        .route("/v1/php/{bot}", crate::php_versions::routes())
        .route("/v1/php/{bot}/runtime", get(crate::runtime_status::read))
        .merge(crate::git_history::routes())
        .merge(crate::scheduler_control::routes())
        .route("/v1/php/{bot}/lifecycle", crate::lifecycle::routes())
        .merge(crate::router_policy::routes())
        .layer(DefaultBodyLimit::max(15_000_000))
        .with_state(Arc::new(FileAccess {
            zone,
            key,
            root,
            edits,
            worktrees,
            router_policies: crate::router_policy::store_from_env()?,
        })))
}
async fn save_file(
    State(state): State<Arc<FileAccess>>,
    Path((bot, path)): Path<(String, String)>,
    headers: HeaderMap,
    body: Bytes,
) -> Result<Json<Value>, StatusCode> {
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "));
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH);
    if !matches!((token, now), (Some(token), Ok(now))
        if crate::browser_grant::session_bot(token, &state.key, &state.zone, now.as_secs(), "zone")
            .is_some_and(|(subject, _)| subject == bot))
    {
        return Err(StatusCode::UNAUTHORIZED);
    }
    tokio::task::spawn_blocking(move || {
        let _fence =
            crate::mutation_fence::acquire_authorized(&bot, &headers, &state.key, &state.zone)?;
        if state.worktrees.configured() {
            let tree = state
                .worktrees
                .open(&bot)
                .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
                .ok_or(StatusCode::NOT_FOUND)?;
            let value: Value =
                serde_json::from_slice(&body).map_err(|_| StatusCode::BAD_REQUEST)?;
            let expected = value["expected"].as_str().ok_or(StatusCode::BAD_REQUEST)?;
            let text = value["text"].as_str().ok_or(StatusCode::BAD_REQUEST)?;
            let stage = state
                .worktrees
                .staging(&tree)
                .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
            return save_result(crate::worktree_save::save(
                &tree, &stage, &path, expected, text,
            ));
        }
        let edit = state.edits.as_ref().ok_or(StatusCode::FORBIDDEN)?;
        let value: Value = serde_json::from_slice(&body).map_err(|_| StatusCode::BAD_REQUEST)?;
        let expected =
            crate::files::bounded_text(&value, "expected").ok_or(StatusCode::BAD_REQUEST)?;
        let text = crate::files::bounded_text(&value, "text").ok_or(StatusCode::BAD_REQUEST)?;
        let mut preview =
            crate::files::preview(&state.root, &bot, &path).map_err(|_| StatusCode::NOT_FOUND)?;
        match edit.save(&bot, &path, &mut preview, expected, text) {
            Ok(true) => Ok(Json(serde_json::json!({"ok": true}))),
            Ok(false) => Err(StatusCode::CONFLICT),
            Err(_) => Err(StatusCode::SERVICE_UNAVAILABLE),
        }
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
}

fn save_result(result: std::io::Result<bool>) -> Result<Json<Value>, StatusCode> {
    match result {
        Ok(true) => Ok(Json(serde_json::json!({"ok": true}))),
        Ok(false) => Err(StatusCode::CONFLICT),
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => Err(StatusCode::CONFLICT),
        Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => Err(StatusCode::LOCKED),
        Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => Err(StatusCode::FORBIDDEN),
        Err(_) => Err(StatusCode::SERVICE_UNAVAILABLE),
    }
}
