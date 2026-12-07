use super::*;

#[test]
fn table_search_is_bounded_and_cannot_mix_with_row_queries() {
    let query = |entries: &[(&str, &str)]| {
        entries
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect()
    };
    assert!(page_params(&query(&[("q", "literal_%")])).is_some());
    assert!(page_params(&query(&[("q", "bad\0name")])).is_none());
    assert!(page_params(&query(&[("q", &"x".repeat(513))])).is_none());
    assert!(page_params(&query(&[("q", "x"), ("table", "x")])).is_none());
}
