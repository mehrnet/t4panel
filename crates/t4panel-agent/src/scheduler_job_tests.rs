use super::activity;

#[test]
fn waiting_is_visible_but_never_overrides_running_or_disabled() {
    assert_eq!(activity(false, true, false, false, true, true), "waiting");
    assert_eq!(activity(true, true, false, false, true, true), "running");
    assert_eq!(activity(false, true, false, false, false, true), "disabled");
    assert_eq!(activity(false, true, true, true, true, true), "paused");
}
