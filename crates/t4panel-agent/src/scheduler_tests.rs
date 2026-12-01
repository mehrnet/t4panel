use super::*;

#[test]
fn utc_minutes_use_epoch_boundaries() {
    assert_eq!(minute(0), 0);
    assert_eq!(minute(59), 0);
    assert_eq!(minute(60), 1);
    assert_eq!(minute(3599), 59);
    assert_eq!(minute(3600), 60);
}
#[test]
fn service_concurrency_stays_bounded() {
    assert_eq!(MAX_CONCURRENT, 4);
    assert!(STATUS_INTERVAL < Duration::from_secs(10));
}

#[test]
fn unknown_and_uninitialized_bots_reserve_capacity() {
    assert_eq!(
        crate::scheduler_poll::occupied_slots(&[Some(false), Some(true), None], 1),
        3
    );
    assert!(crate::scheduler_poll::occupied_slots(&[None, None, None], 1) >= MAX_CONCURRENT);
    assert_eq!(
        crate::scheduler_poll::occupied_slots(&[Some(false), Some(false)], 0),
        0
    );
}
