//! Durable per-bot queue and launch transitions.
use super::{Job, now, state_path};
use crate::scheduler_state::State;
use std::process::{Command, Stdio};

const RUNNER: &str = "/usr/local/libexec/t4panel/run-cron.py";

fn coalesced_minutes(state: &State, pending: u64, now: u64) -> u64 {
    now.saturating_sub(state.capacity_counted_through.unwrap_or(pending))
}

fn launch_time(minute: u64, clock: impl FnOnce() -> std::io::Result<u64>) -> Option<u64> {
    clock().ok().filter(|seconds| seconds / 60 >= minute)
}

impl Job {
    fn commit(&mut self, change: impl FnOnce(&mut State)) -> bool {
        match crate::scheduler_commit::update(&mut self.state, &state_path(&self.bot), change) {
            Ok(()) => {
                self.write_fault = false;
                true
            }
            Err(error) => {
                if !self.write_fault {
                    eprintln!("scheduler state commit failed for {}: {error}", self.bot);
                }
                self.write_fault = true;
                false
            }
        }
    }

    pub(crate) fn defer_capacity(&mut self, minute: u64) {
        if self.pending_minute.is_none() && self.commit(|state| state.pending_minute = Some(minute))
        {
            self.pending_minute = Some(minute);
        }
    }

    pub(crate) fn cancel_pending(&mut self) -> bool {
        if self.pending_minute.is_none() {
            return true;
        }
        if !self.commit(|state| {
            state.pending_minute = None;
            state.capacity_counted_through = None;
        }) {
            return false;
        }
        self.pending_minute = None;
        true
    }

    pub(crate) fn start(&mut self, minute: u64, _sampled_now: u64) -> bool {
        let started = match launch_time(minute, now) {
            Some(started) => started,
            None => return false,
        };
        if self.pending_minute.is_some() && !self.coalesce_capacity(started / 60) {
            return false;
        }
        if !self.commit(|state| {
            state.pending_minute = None;
            state.capacity_counted_through = None;
            state.start(started);
        }) {
            return false;
        }
        self.pending_minute = None;
        self.last_minute = started / 60;
        match Command::new(RUNNER)
            .arg(&self.bot)
            .env_clear()
            .env("PATH", "/usr/sbin:/usr/bin:/sbin:/bin")
            .env(
                "T4PANEL_SCHEDULER_CGROUP",
                std::env::var("T4PANEL_SCHEDULER_CGROUP").unwrap_or_else(|_| "0".into()),
            )
            .stdin(Stdio::null())
            .spawn()
        {
            Ok(child) => self.child = Some(child),
            Err(error) => {
                eprintln!("scheduler spawn failed for {}: {error}", self.bot);
                self.state.finish(started, Some(-1));
                if let Err(error) = self.save() {
                    eprintln!("scheduler state save failed for {}: {error}", self.bot);
                }
            }
        }
        true
    }

    pub(crate) fn skipped(&mut self, minute: u64, overlap: bool) {
        let change = |state: &mut State| {
            state.pending_minute = None;
            state.capacity_counted_through = None;
            if overlap {
                state.overlap_skips = state.overlap_skips.saturating_add(1);
            } else {
                state.skipped_or_exit_75 = state.skipped_or_exit_75.saturating_add(1);
            }
        };
        if self.pending_minute.is_some() {
            if !self.commit(change) {
                return;
            }
        } else {
            change(&mut self.state);
            if let Err(error) = self.state.save_transient(&state_path(&self.bot)) {
                eprintln!("scheduler state save failed for {}: {error}", self.bot);
            }
        }
        self.pending_minute = None;
        self.last_minute = minute;
    }

    pub(crate) fn coalesce_capacity(&mut self, minute: u64) -> bool {
        let missed = coalesced_minutes(&self.state, self.pending_minute.unwrap_or(minute), minute);
        if missed == 0 {
            return true;
        }
        if !self.commit(|state| {
            state.capacity_coalesced = state.capacity_coalesced.saturating_add(missed);
            state.capacity_counted_through = Some(minute);
        }) {
            return false;
        }
        self.last_minute = minute;
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn counts_each_later_minute_once_even_after_restart() {
        let mut state = State::default();
        assert_eq!(coalesced_minutes(&state, 100, 103), 3);
        state.capacity_counted_through = Some(103);
        assert_eq!(coalesced_minutes(&state, 100, 103), 0);
        assert_eq!(coalesced_minutes(&state, 100, 104), 1);
    }

    #[test]
    fn launch_uses_fresh_clock_and_refuses_backward_jump() {
        assert_eq!(launch_time(100, || Ok(102 * 60)), Some(102 * 60));
        assert_eq!(launch_time(100, || Ok(99 * 60)), None);
        assert_eq!(
            launch_time(100, || Err(std::io::ErrorKind::Other.into())),
            None
        );
    }
}
