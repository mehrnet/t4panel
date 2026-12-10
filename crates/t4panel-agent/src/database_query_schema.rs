//! Recognize supported schema changes without allowing arbitrary SQL commands.

pub(super) fn is_write(sql: &str) -> bool {
    let words: Vec<_> = sql.split_ascii_whitespace().take(3).collect();
    let starts = |prefix: &[&str]| {
        words.len() >= prefix.len()
            && words
                .iter()
                .zip(prefix)
                .all(|(value, expected)| value.eq_ignore_ascii_case(expected))
    };
    [
        &["CREATE", "TABLE"][..],
        &["CREATE", "INDEX"],
        &["CREATE", "UNIQUE", "INDEX"],
        &["ALTER", "TABLE"],
        &["DROP", "TABLE"],
        &["DROP", "INDEX"],
        &["TRUNCATE", "TABLE"],
        &["RENAME", "TABLE"],
    ]
    .iter()
    .any(|prefix| starts(prefix))
}
