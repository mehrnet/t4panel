//! Bound concurrent large import bodies before JSON extraction.
use axum::{extract::Request, http::StatusCode, middleware::Next, response::Response};
use std::time::Duration;
use tokio::sync::Semaphore;

static PERMITS: Semaphore = Semaphore::const_new(4);

pub(crate) async fn limit(request: Request, next: Next) -> Result<Response, StatusCode> {
    let _permit = PERMITS
        .try_acquire()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    tokio::time::timeout(Duration::from_secs(60), next.run(request))
        .await
        .map_err(|_| StatusCode::REQUEST_TIMEOUT)
}
