//! Durable per-bot queue and launch transitions.
use super::{Job, state_path};
use crate::scheduler_state::State;
use std::process::{Command, Stdio};

const RUNNER: &str = "/usr/local/libexec/t4panel/run-cron.py";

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
        if !self.commit(|state| state.pending_minute = None) {
            return false;
        }
        self.pending_minute = None;
        true
    }

    pub(crate) fn start(&mut self, minute: u64, now: u64) -> bool {
        if !self.commit(|state| {
            state.pending_minute = None;
            state.start(now);
        }) {
            return false;
        }
        self.pending_minute = None;
        self.last_minute = minute;
        match Command::new(RUNNER)
            .arg(&self.bot)
            .env_clear()
            .env("PATH", "/usr/sbin:/usr/bin:/sbin:/bin")
            .stdin(Stdio::null())
            .spawn()
        {
            Ok(child) => self.child = Some(child),
            Err(error) => {
                eprintln!("scheduler spawn failed for {}: {error}", self.bot);
                self.state.finish(now, Some(-1));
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

    pub(crate) fn capacity_skipped(&mut self, minute: u64) -> bool {
        if !self.commit(|state| {
            state.pending_minute = None;
            state.capacity_skips = state.capacity_skips.saturating_add(1);
        }) {
            return false;
        }
        self.pending_minute = None;
        self.last_minute = minute;
        true
    }
}
