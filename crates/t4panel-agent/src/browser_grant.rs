use axum::{
    Json,
    extract::State,
    http::{HeaderMap, StatusCode, header},
};
use hmac::{Hmac, Mac};
use serde_json::{Value, json};
use sha2::Sha256;
use std::{
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};

type Key = Hmac<Sha256>;

pub fn session_bot<'a>(
    token: &'a str,
    key: &[u8; 32],
    zone: &str,
    now: u64,
    kind: &str,
) -> Option<(&'a str, u64)> {
    session_details(token, key, zone, now, kind).map(|(bot, deadline, _)| (bot, deadline))
}

fn session_details<'a>(
    token: &'a str,
    key: &[u8; 32],
    zone: &str,
    now: u64,
    kind: &str,
) -> Option<(&'a str, u64, Option<u64>)> {
    if token.len() > 256 {
        return None;
    }
    let (claims, signature) = token.split_once('.')?;
    let mut mac = Key::new_from_slice(key).ok()?;
    mac.update(claims.as_bytes());
    mac.verify_slice(&crate::read_grant::decode_hex(signature)?)
        .ok()?;
    let mut fields = claims.split(':');
    let (version, bot, target) = (fields.next()?, fields.next()?, fields.next()?);
    let current_epoch = crate::access_epoch::current(bot).ok()?;
    let epoch_version = match kind {
        "zone" => "zone2",
        "exchange" => "exchange2",
        "relocate" => "relocate2",
        _ => return None,
    };
    let token_epoch = if version == epoch_version {
        Some(fields.next()?.parse::<u64>().ok()?)
    } else {
        None
    };
    let expiry = fields.next()?.parse::<u64>().ok()?;
    let deadline = fields.next()?.parse::<u64>().ok()?;
    let limit = if kind == "zone" { 3600 } else { 30 };
    (fields.next().is_none()
        && (kind != "relocate"
            || (current_epoch.is_some()
                && std::env::var_os("T4PANEL_AGENT_ACCESS_GATE_ROOT").is_some()
                && std::env::var_os("T4PANEL_AGENT_REVOCATION_ROOT").is_some()))
        && ((current_epoch.is_none() && version == kind && token_epoch.is_none())
            || (current_epoch.is_some()
                && version == epoch_version
                && token_epoch == current_epoch)
            || (kind == "zone"
                && version == "zone"
                && current_epoch.is_some_and(|epoch| {
                    crate::epoch_transition::allowed(bot, epoch, now, deadline)
                })))
        && target == zone
        && crate::bot_id::valid(bot)
        && crate::access_gate::allowed(bot)
        && crate::session_revocation::allowed(bot, deadline)
        && expiry > now
        && expiry <= now.saturating_add(limit)
        && deadline >= expiry
        && deadline <= now.saturating_add(8 * 3600))
    .then_some((bot, deadline, current_epoch))
}

pub async fn refresh(
    State(config): State<Arc<(String, [u8; 32])>>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .as_secs();
    let (bot, deadline, epoch) = session_details(token, &config.1, &config.0, now, "zone")
        .or_else(|| session_details(token, &config.1, &config.0, now, "exchange"))
        .or_else(|| session_details(token, &config.1, &config.0, now, "relocate"))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    if !crate::session_revocation::observe(bot, deadline).await? {
        return Err(StatusCode::UNAUTHORIZED);
    }
    let expires = (now + 3600).min(deadline);
    let claims = match epoch {
        Some(value) => format!("zone2:{bot}:{}:{value}:{expires}:{deadline}", config.0),
        None => format!("zone:{bot}:{}:{expires}:{deadline}", config.0),
    };
    let mut mac = Key::new_from_slice(&config.1).expect("fixed HMAC key");
    mac.update(claims.as_bytes());
    let signature = mac.finalize().into_bytes();
    Ok(Json(json!({
        "accessToken": format!("{claims}.{signature:x}"),
        "expiresAt": expires * 1000
    })))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn verifies_time_zone_and_token_kind() {
        let key = [12; 32];
        let claims = "zone:8863203143:pizza:3700:28900";
        let mut mac = Key::new_from_slice(&key).unwrap();
        mac.update(claims.as_bytes());
        let token = format!("{claims}.{:x}", mac.finalize().into_bytes());
        assert_eq!(
            session_bot(&token, &key, "pizza", 100, "zone"),
            Some(("8863203143", 28900))
        );
        assert!(session_bot(&token, &key, "pasta", 100, "zone").is_none());
        assert!(session_bot(&token, &key, "pizza", 3700, "zone").is_none());
        assert!(session_bot(&token, &key, "pizza", 100, "exchange").is_none());
        assert!(session_bot(&token, &[0; 32], "pizza", 100, "zone").is_none());

        let claims = "zone:7654321098:pizza:3700:28900";
        let mut mac = Key::new_from_slice(&key).unwrap();
        mac.update(claims.as_bytes());
        let token = format!("{claims}.{:x}", mac.finalize().into_bytes());
        assert_eq!(
            session_bot(&token, &key, "pizza", 100, "zone"),
            Some(("7654321098", 28900))
        );
    }
}
