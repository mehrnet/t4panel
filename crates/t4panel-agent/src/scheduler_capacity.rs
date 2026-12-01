//! Track one pending UTC-minute tick while all runner slots are occupied.
pub(crate) fn expired(pending: Option<u64>, current: u64) -> Option<u64> {
    pending.filter(|minute| *minute < current)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn holds_one_tick_during_a_minute_and_expires_it_at_the_next_boundary() {
        assert_eq!(expired(None, 100), None);
        assert_eq!(expired(Some(100), 100), None);
        assert_eq!(expired(Some(100), 101), Some(100));
        assert_eq!(expired(Some(101), 100), None);
    }
}
