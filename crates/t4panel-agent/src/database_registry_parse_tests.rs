use super::*;

fn binding(bot: &str, database: &str, user: &str, writable: bool) -> serde_json::Value {
    serde_json::json!({"botId": bot, "socket": "/run/mysql.sock", "database": database,
        "username": user, "password": "synthetic", "writable": writable})
}

#[test]
fn roster_accepts_independent_scoped_databases_and_write_flags() {
    let document = serde_json::json!({"schema": 1, "bindings": [
        binding("8863203143", "first", "one", true), binding("8973044179", "second", "two", false)
    ]});
    let result = parse(document.to_string().as_bytes()).unwrap();
    assert_eq!(result.connections.len(), 2);
    assert!(result.editable_bots.contains("8863203143"));
    assert!(!result.editable_bots.contains("8973044179"));
}

#[test]
fn roster_rejects_duplicate_bindings_invalid_values_and_unknown_fields() {
    let first = binding("8863203143", "first", "one", true);
    for other in [binding("8863203143", "second", "two", false),
                  binding("8973044179", "first", "two", false),
                  binding("8973044179", "second", "one", false),
                  binding("../bad", "second", "two", false)] {
        let document = serde_json::json!({"schema": 1, "bindings": [first, other]});
        assert!(parse(document.to_string().as_bytes()).is_err());
    }
    assert!(parse(br#"{"schema":1,"bindings":[],"unknown":true}"#).is_err());
    assert!(parse(br#"{"schema":2,"bindings":[]}"#).is_err());
    assert!(parse(br#"{"schema":1,"bindings":[{"botId":"8863203143"}]}"#).is_err());
}
