use super::{Job, activity};
use crate::scheduler_state::State;

#[test]
fn waiting_is_visible_but_never_overrides_running_or_disabled() {
    assert_eq!(activity(false, true, false, false, true, true), "waiting");
    assert_eq!(activity(true, true, false, false, true, true), "running");
    assert_eq!(activity(false, true, false, false, false, true), "disabled");
    assert_eq!(activity(false, true, true, true, true, true), "paused");
}

#[test]
fn restored_pending_tick_is_due_but_future_tick_is_rejected() {
    let state = State {
        pending_minute: Some(100),
        ..State::default()
    };
    let job = Job::from_state("8863203143".into(), 100, state.clone()).unwrap();
    assert_eq!(job.pending_minute, Some(100));
    assert_eq!(job.last_minute, 99);
    assert!(Job::from_state("8863203143".into(), 99, state).is_err());
}
