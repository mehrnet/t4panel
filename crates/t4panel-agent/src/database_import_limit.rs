//! Bound concurrent large import bodies before JSON extraction.
use crate::{database::Access, database_query};
use axum::{
    extract::{Path, Request, State},
    http::{HeaderMap, StatusCode},
    middleware::Next,
    response::Response,
};
use std::{sync::Arc, time::Duration};
use tokio::sync::Semaphore;

static PERMITS: Semaphore = Semaphore::const_new(4);

pub(crate) async fn limit(
    State(access): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    request: Request,
    next: Next,
) -> Result<Response, StatusCode> {
    database_query::authorize(&headers, &access, &bot)?;
    let _permit = PERMITS
        .try_acquire()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    tokio::time::timeout(Duration::from_secs(60), next.run(request))
        .await
        .map_err(|_| StatusCode::REQUEST_TIMEOUT)
}
