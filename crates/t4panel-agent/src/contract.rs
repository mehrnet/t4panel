use serde_json::Value;

pub fn is_agent_message(value: &Value) -> bool {
    let Some(message) = value.as_object() else {
        return false;
    };
    if value["version"].as_f64() != Some(1.0) {
        return false;
    }
    let fields = |keys: &[&str]| {
        message
            .keys()
            .all(|key| matches!(key.as_str(), "version" | "kind") || keys.contains(&key.as_str()))
    };

    match value["kind"].as_str() {
        Some("capabilities_request") => fields(&[]),
        Some("capabilities") => fields(&["readOnly"]) && value["readOnly"].as_bool() == Some(true),
        Some("workspace_read") => {
            fields(&["botId", "view", "limit", "cursor"])
                && value["botId"].as_str().is_some_and(|id| {
                    (1..=20).contains(&id.len())
                        && !id.starts_with('0')
                        && id.bytes().all(|byte| byte.is_ascii_digit())
                })
                && matches!(value["view"].as_str(), Some("files" | "tables"))
                && value["limit"]
                    .as_f64()
                    .is_some_and(|limit| (1.0..=100.0).contains(&limit) && limit.fract() == 0.0)
                && valid_cursor(message.get("cursor"))
        }
        Some("workspace_page") => {
            fields(&["names", "nextCursor"])
                && value["names"].as_array().is_some_and(|names| {
                    names.len() <= 100
                        && names
                            .iter()
                            .all(|name| name.as_str().is_some_and(|name| !name.is_empty()))
                })
                && valid_cursor(message.get("nextCursor"))
        }
        Some("error") => {
            fields(&["code"])
                && matches!(
                    value["code"].as_str(),
                    Some("unsupported_version" | "invalid_request" | "not_found" | "unavailable")
                )
        }
        _ => false,
    }
}

fn valid_cursor(field: Option<&Value>) -> bool {
    field.is_none_or(|field| {
        field.as_str().is_some_and(|token| {
            (1..=512).contains(&token.len())
                && token
                    .bytes()
                    .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
        })
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_shared_messages() {
        let fixtures: Value = serde_json::from_str(include_str!(
            "../../../contracts/fixtures/agent-messages.json"
        ))
        .unwrap();
        for fixture in fixtures.as_array().unwrap() {
            assert_eq!(
                is_agent_message(&fixture["message"]),
                fixture["valid"].as_bool().unwrap(),
                "{}",
                fixture["name"]
            );
        }
    }
}
