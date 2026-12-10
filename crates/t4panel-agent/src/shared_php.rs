use axum::http::StatusCode;
use serde_json::{Value, json};
use std::{
    io::{Read, Write},
    os::unix::net::UnixStream,
    time::Duration,
};

const SOCKET: &str = "/run/t4panel-lifecycle/php-control.sock";
const VERSIONS: &[&str] = &["7.4", "8.1", "8.2", "8.3", "8.4", "8.5", "8.6"];

pub(crate) fn enabled() -> Result<bool, StatusCode> {
    match std::env::var("T4PANEL_AGENT_SHARED_PHP").as_deref() {
        Err(std::env::VarError::NotPresent) | Ok("0") => Ok(false),
        Ok("1") => Ok(true),
        _ => Err(StatusCode::SERVICE_UNAVAILABLE),
    }
}

fn parse(response: &[u8], bot: &str, requested: Option<&str>) -> Result<String, StatusCode> {
    let value: Value = serde_json::from_slice(response).map_err(|_| StatusCode::BAD_GATEWAY)?;
    if value["ok"] != true {
        return Err(match value["error"].as_str() {
            Some("invalid") => StatusCode::BAD_REQUEST,
            Some("unavailable") => StatusCode::UNPROCESSABLE_ENTITY,
            Some("busy") => StatusCode::CONFLICT,
            _ => StatusCode::SERVICE_UNAVAILABLE,
        });
    }
    let version = value["data"]["phpVersion"]
        .as_str()
        .ok_or(StatusCode::BAD_GATEWAY)?;
    if value["data"]["botId"].as_str() != Some(bot)
        || !VERSIONS.contains(&version)
        || requested.is_some_and(|expected| expected != version)
    {
        return Err(StatusCode::BAD_GATEWAY);
    }
    Ok(version.to_owned())
}

pub(crate) fn exchange(bot: &str, version: Option<&str>) -> Result<String, StatusCode> {
    let mut socket = UnixStream::connect(SOCKET).map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    socket
        .set_read_timeout(Some(Duration::from_secs(340)))
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let request = match version {
        Some(value) => json!({"action":"change","botId":bot,"version":value}),
        None => json!({"action":"status","botId":bot}),
    };
    let mut bytes = serde_json::to_vec(&request).map_err(|_| StatusCode::BAD_REQUEST)?;
    bytes.push(b'\n');
    socket
        .write_all(&bytes)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    socket
        .shutdown(std::net::Shutdown::Write)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let mut response = Vec::new();
    socket
        .take(4097)
        .read_to_end(&mut response)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    if response.len() > 4096 {
        return Err(StatusCode::BAD_GATEWAY);
    }
    parse(&response, bot, version)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shared_response_is_bound_to_bot_and_requested_version() {
        let body = br#"{"ok":true,"data":{"botId":"8863203143","phpVersion":"8.5"}}"#;
        assert_eq!(parse(body, "8863203143", Some("8.5")).unwrap(), "8.5");
        assert_eq!(
            parse(body, "8973044179", None),
            Err(StatusCode::BAD_GATEWAY)
        );
        assert_eq!(
            parse(body, "8863203143", Some("8.2")),
            Err(StatusCode::BAD_GATEWAY)
        );
        assert_eq!(
            parse(
                br#"{"ok":false,"error":"unavailable"}"#,
                "8863203143",
                None
            ),
            Err(StatusCode::UNPROCESSABLE_ENTITY)
        );
    }
}
