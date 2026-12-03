use hmac::{Hmac, Mac};
use sha2::Sha256;

pub fn decode_hex(value: &str) -> Option<[u8; 32]> {
    if value.len() != 64 || !value.is_ascii() {
        return None;
    }
    let mut decoded = [0; 32];
    for (index, byte) in decoded.iter_mut().enumerate() {
        *byte = u8::from_str_radix(value.get(index * 2..index * 2 + 2)?, 16).ok()?;
    }
    Some(decoded)
}

pub fn permits(token: &str, key: &[u8; 32], bot: &str, zone: &str, view: &str, now: u64) -> bool {
    if !crate::bot_id::valid(bot) || !matches!(view, "files" | "database") {
        return false;
    }
    let Some((claims, signature)) = token.split_once('.') else {
        return false;
    };
    let Some(signature) = decode_hex(signature) else {
        return false;
    };
    let mut mac = Hmac::<Sha256>::new_from_slice(key).expect("HMAC accepts 32-byte keys");
    mac.update(claims.as_bytes());
    if mac.verify_slice(&signature).is_err() {
        return false;
    }
    let fields: Vec<_> = claims.split(':').collect();
    let ["v1", grant_bot, grant_zone, grant_view, expires] = fields.as_slice() else {
        return false;
    };
    *grant_bot == bot
        && *grant_zone == zone
        && *grant_view == view
        && crate::access_gate::allowed(bot)
        && matches!(crate::access_epoch::current(bot), Ok(None))
        && expires
            .parse::<u64>()
            .is_ok_and(|time| time > now && time <= now.saturating_add(30))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn verifies_shared_grant_and_rejects_scope_mismatches() {
        let fixture: serde_json::Value =
            serde_json::from_str(include_str!("../../../contracts/fixtures/read-grant.json"))
                .unwrap();
        let token = fixture["token"].as_str().unwrap();
        let key = decode_hex(fixture["key"].as_str().unwrap()).unwrap();
        let bot = fixture["botId"].as_str().unwrap();
        let zone = fixture["zoneId"].as_str().unwrap();
        let view = fixture["view"].as_str().unwrap();
        let now = fixture["now"].as_u64().unwrap();
        assert!(permits(token, &key, bot, zone, view, now));
        assert!(!permits(token, &key, "8973044179", zone, view, now));
        assert!(!permits(token, &key, bot, "pasta", view, now));
        assert!(!permits(token, &key, bot, zone, "database", now));
        assert!(!permits(token, &key, bot, zone, "write", now));
        assert!(!permits(token, &key, bot, zone, view, now + 30));
        assert!(!permits(token, &[0; 32], bot, zone, view, now));

        let key = [17; 32];
        let claims = "v1:7654321098:pizza:files:130";
        let mut mac = Hmac::<Sha256>::new_from_slice(&key).unwrap();
        mac.update(claims.as_bytes());
        let token = format!("{claims}.{:x}", mac.finalize().into_bytes());
        assert!(permits(&token, &key, "7654321098", "pizza", "files", 100));
    }
}
