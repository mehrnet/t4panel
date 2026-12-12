use axum::{extract::Request, middleware::Next, response::Response};
use serde_json::json;

pub async fn record(request: Request, next: Next) -> Response {
    let mut segments = request.uri().path().split('/');
    let operation = match (segments.nth(1), segments.next()) {
        (Some("v1"), Some("files")) if request.method() == axum::http::Method::PUT => "file_save",
        (Some("v1"), Some("files")) => "files",
        (Some("v1"), Some("download")) => "file_download",
        (Some("v1"), Some("database")) if request.method() == axum::http::Method::PUT => {
            "database_save"
        }
        (Some("v1"), Some("database")) if request.method() == axum::http::Method::POST => {
            "database_operation"
        }
        (Some("v1"), Some("database")) => "database",
        (Some("v1"), Some("read-access")) => "read_access",
        (Some("v1"), Some("session"))
            if request.method() == axum::http::Method::POST
                && request.uri().path() == "/v1/session/revoke" =>
        {
            "session_revoke"
        }
        _ => return next.run(request).await,
    };
    let bot = segments
        .next()
        .filter(|bot| crate::bot_id::valid(bot))
        .map(str::to_owned);
    let request_id = request
        .headers()
        .get("x-request-id")
        .and_then(|value| value.to_str().ok())
        .filter(|value| valid_request_id(value))
        .map(str::to_owned);
    let response = next.run(request).await;
    println!(
        "{}",
        json!({
            "component": "agent", "operation": operation, "bot": bot,
            "requestId": request_id, "status": response.status().as_u16()
        })
    );
    response
}

fn valid_request_id(value: &str) -> bool {
    value.len() == 36
        && value.bytes().enumerate().all(|(index, byte)| {
            if matches!(index, 8 | 13 | 18 | 23) {
                byte == b'-'
            } else {
                byte.is_ascii_hexdigit()
            }
        })
}
