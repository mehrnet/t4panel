//! Commit one bot's scheduler transition before exposing or executing it.
use crate::scheduler_state::State;
use std::{io, path::Path};

pub(crate) fn update(
    state: &mut State,
    path: &Path,
    change: impl FnOnce(&mut State),
) -> io::Result<()> {
    let mut next = state.clone();
    change(&mut next);
    next.save(path)?;
    *state = next;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs, os::unix::fs::PermissionsExt};

    #[test]
    fn failed_commit_does_not_change_live_state_and_success_survives_reload() {
        let root = std::env::temp_dir().join(format!("t4panel-tick-commit-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
        let path = root.join("state.json");
        let mut state = State::default();
        fs::create_dir(&path).unwrap();
        assert!(update(&mut state, &path, |next| next.pending_minute = Some(42)).is_err());
        assert_eq!(state.pending_minute, None);
        fs::remove_dir(&path).unwrap();
        update(&mut state, &path, |next| next.pending_minute = Some(42)).unwrap();
        assert_eq!(State::load(&path).unwrap().pending_minute, Some(42));
        update(&mut state, &path, |next| {
            next.pending_minute = None;
            next.start(42 * 60);
        })
        .unwrap();
        let mut restored = State::load(&path).unwrap();
        assert!(restored.running && restored.pending_minute.is_none());
        restored.recover();
        assert_eq!(restored.interrupted, 1);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn measure_thousand_durable_tick_commits_when_requested() {
        if std::env::var_os("T4PANEL_TEST_DURABLE_BENCH").is_none() {
            return;
        }
        let root = std::env::temp_dir().join(format!("t4panel-tick-bench-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let started = std::time::Instant::now();
        for bot in 0..1000 {
            let mut state = State::default();
            update(&mut state, &root.join(format!("{bot}.json")), |next| {
                next.pending_minute = Some(42);
            })
            .unwrap();
        }
        println!(
            "1000 durable queued-tick commits: {} ms",
            started.elapsed().as_millis()
        );
        assert_eq!(
            State::load(&root.join("999.json")).unwrap().pending_minute,
            Some(42)
        );
        fs::remove_dir_all(root).unwrap();
    }
}
