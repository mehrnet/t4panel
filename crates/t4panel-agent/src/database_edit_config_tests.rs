use super::*;

fn bindings() -> HashMap<String, MySqlConnectOptions> {
    ["8863203143", "8973044179"]
        .into_iter()
        .map(|bot| (bot.into(), MySqlConnectOptions::new()))
        .collect()
}

#[test]
fn read_only_by_default_and_explicit_single_or_multiple_bots() {
    let db = bindings();
    assert!(parse(None, None, &db).unwrap().is_empty());
    assert!(parse(None, Some("[]"), &db).unwrap().is_empty());
    assert_eq!(parse(Some("8863203143"), None, &db).unwrap().len(), 1);
    let bots = parse(None, Some(r#"["8863203143","8973044179"]"#), &db).unwrap();
    assert_eq!(bots.len(), 2);
    assert!(bots.contains("8863203143") && bots.contains("8973044179"));
}

#[test]
fn invalid_duplicate_unbound_and_ambiguous_configs_fail_closed() {
    let db = bindings();
    for roster in [
        "",
        "{}",
        "[1]",
        r#"["8863203143","8863203143"]"#,
        r#"["../8863203143"]"#,
        r#"["7654321098"]"#,
    ] {
        assert!(parse(None, Some(roster), &db).is_err());
    }
    assert!(parse(Some(""), None, &db).is_err());
    assert!(parse(Some("7654321098"), None, &db).is_err());
    assert!(parse(Some("8863203143"), Some("[]"), &db).is_err());
    assert!(parse(None, Some(&" ".repeat(MAX_ROSTER_BYTES + 1)), &db).is_err());
    let oversized = serde_json::to_string(&vec!["8863203143"; MAX_BOTS + 1]).unwrap();
    assert!(parse(None, Some(&oversized), &db).is_err());
}
