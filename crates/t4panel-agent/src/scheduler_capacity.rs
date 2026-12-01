//! Track one pending UTC-minute tick while all runner slots are occupied.
pub(crate) fn expired(pending: &mut Option<u64>, current: u64) -> Option<u64> {
    if pending.is_some_and(|minute| minute < current) {
        pending.take()
    } else {
        None
    }
}

pub(crate) fn defer(pending: &mut Option<u64>, current: u64) {
    pending.get_or_insert(current);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn holds_one_tick_during_a_minute_and_expires_it_at_the_next_boundary() {
        let mut pending = None;
        defer(&mut pending, 100);
        defer(&mut pending, 100);
        assert_eq!(expired(&mut pending, 100), None);
        assert_eq!(pending, Some(100));
        assert_eq!(expired(&mut pending, 101), Some(100));
        assert_eq!(expired(&mut pending, 101), None);
        defer(&mut pending, 101);
        assert_eq!(pending, Some(101));
    }
}
