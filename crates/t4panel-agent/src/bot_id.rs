pub(crate) fn valid(value: &str) -> bool {
    (1..=20).contains(&value.len())
        && !value.starts_with('0')
        && value.bytes().all(|byte| byte.is_ascii_digit())
}

#[cfg(test)]
mod tests {
    use super::valid;

    #[test]
    fn accepts_positive_decimal_ids_and_rejects_ambiguous_values() {
        assert!(valid("8863203143"));
        assert!(valid("7654321098"));
        assert!(valid("12345678901234567890"));
        for value in ["", "0", "0123", "-1", "1x", "123456789012345678901"] {
            assert!(!valid(value), "accepted invalid bot ID {value:?}");
        }
    }
}
