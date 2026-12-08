//! Bound concurrent large import bodies before JSON extraction.
use crate::{database::Access, database_query};
use axum::{
    extract::{Path, Request, State},
    http::{HeaderMap, StatusCode},
    middleware::Next,
    response::Response,
};
use std::{
    collections::HashMap,
    sync::{Arc, LazyLock, Mutex, Weak},
    time::Duration,
};
use tokio::sync::Semaphore;

static PERMITS: Semaphore = Semaphore::const_new(4);
static BOTS: LazyLock<Mutex<HashMap<String, Weak<Semaphore>>>> =
    LazyLock::new(|| Mutex::new(HashMap::new()));

fn bot_semaphore(bot: &str) -> Result<Arc<Semaphore>, StatusCode> {
    let mut bots = BOTS.lock().map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    bots.retain(|_, entry| entry.strong_count() > 0);
    if let Some(existing) = bots.get(bot).and_then(Weak::upgrade) {
        return Ok(existing);
    }
    let semaphore = Arc::new(Semaphore::new(1));
    bots.insert(bot.to_owned(), Arc::downgrade(&semaphore));
    Ok(semaphore)
}

pub(crate) async fn limit(
    State(access): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    request: Request,
    next: Next,
) -> Result<Response, StatusCode> {
    database_query::authorize(&headers, &access, &bot)?;
    let _bot_permit = bot_semaphore(&bot)?
        .try_acquire_owned()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let _permit = PERMITS
        .try_acquire()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    tokio::time::timeout(Duration::from_secs(60), next.run(request))
        .await
        .map_err(|_| StatusCode::REQUEST_TIMEOUT)
}
