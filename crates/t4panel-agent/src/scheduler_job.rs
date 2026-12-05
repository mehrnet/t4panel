//! Per-tenant locks, launch state, and bounded scheduler observations.
use crate::scheduler_state::State;
use rustix::fs::{FlockOperation, Mode, OFlags, flock, open};
use serde_json::json;
use std::{
    fs::{self, OpenOptions},
    io::{self, Write},
    os::fd::AsFd,
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::{Path, PathBuf},
    process::Child,
    time::{SystemTime, UNIX_EPOCH},
};

const STATUS_ROOT: &str = "/run/t4panel-scheduler";
const STATE_ROOT: &str = "/var/lib/t4panel-scheduler";

pub(crate) struct Job {
    pub bot: String,
    pub last_minute: u64,
    pub pending_minute: Option<u64>,
    pub enabled: bool,
    child: Option<Child>,
    state: State,
    ownership_known: bool,
    write_fault: bool,
}

impl Job {
    pub(crate) fn new(bot: String, current_minute: u64) -> io::Result<Self> {
        let state = State::load(&state_path(&bot))?;
        let job = Self::from_state(bot, current_minute, state)?;
        job.save()?;
        Ok(job)
    }

    fn from_state(bot: String, current_minute: u64, state: State) -> io::Result<Self> {
        let pending = state.pending_minute;
        if !crate::scheduler_capacity::valid_pending(pending, current_minute)
            || state
                .capacity_counted_through
                .is_some_and(|minute| minute > current_minute)
        {
            return Err(io::Error::other("invalid pending scheduler minute"));
        }
        if pending.is_some_and(|minute| {
            state
                .last_start
                .is_some_and(|started| started / 60 >= minute)
        }) {
            return Err(io::Error::other(
                "pending scheduler minute conflicts with prior execution",
            ));
        }
        let mut job = Self {
            last_minute: state.last_start.map_or_else(
                || pending.unwrap_or(current_minute),
                |started| {
                    pending.map_or(current_minute.max(started / 60), |minute| {
                        minute.max(started / 60)
                    })
                },
            ),
            state,
            bot,
            pending_minute: pending,
            enabled: true,
            child: None,
            ownership_known: false,
            write_fault: false,
        };
        job.state.recover();
        Ok(job)
    }

    pub(crate) fn poll(&mut self, now: u64) -> io::Result<bool> {
        let finished = self
            .child
            .as_mut()
            .map(Child::try_wait)
            .transpose()?
            .flatten();
        if let Some(status) = finished {
            crate::scheduler_commit::update(&mut self.state, &state_path(&self.bot), |state| {
                state.finish(now, status.code());
            })?;
            self.ownership_known |= status.success();
            self.child = None;
        }
        Ok(self.child.is_some() || self.runner_active()?)
    }

    pub(crate) fn runner_active(&self) -> io::Result<bool> {
        let parent = Path::new("/run/lock");
        let directory = fs::symlink_metadata(parent)?;
        let mode = directory.mode() & 0o7777;
        if !directory.is_dir() || directory.uid() != 0 || (mode & 0o022 != 0 && mode & 0o1000 == 0)
        {
            return Err(io::Error::other("unsafe PHP lock directory"));
        }
        let path = parent.join(format!("t4panel-{}-php.lock", self.bot));
        let fd = open(
            path,
            OFlags::RDWR | OFlags::NOFOLLOW | OFlags::CLOEXEC,
            Mode::empty(),
        )
        .map_err(io::Error::from)?;
        let file = fs::File::from(fd);
        let metadata = file.metadata()?;
        if !metadata.is_file()
            || metadata.uid() != 0
            || metadata.nlink() != 1
            || metadata.mode() & 0o7777 != 0o600
        {
            return Err(io::Error::other("unsafe tenant PHP lock"));
        }
        match flock(&file, FlockOperation::NonBlockingLockExclusive) {
            Ok(()) => {
                let active = crate::scheduler_cgroup::active(&self.bot);
                flock(file.as_fd(), FlockOperation::Unlock).map_err(io::Error::from)?;
                active
            }
            Err(error) if error == rustix::io::Errno::WOULDBLOCK => Ok(true),
            Err(error) => Err(io::Error::from(error)),
        }
    }

    pub(crate) fn draining(&self) -> io::Result<bool> {
        let root = Path::new("/run/t4panel-runtime");
        let directory = fs::symlink_metadata(root)?;
        if !directory.is_dir() || directory.uid() != 0 || directory.mode() & 0o022 != 0 {
            return Err(io::Error::other("unsafe tenant runtime root"));
        }
        let runtime = root.join(&self.bot);
        let runtime_meta = fs::symlink_metadata(&runtime)?;
        if !runtime_meta.is_dir() || runtime_meta.uid() != 0 || runtime_meta.mode() & 0o022 != 0 {
            return Err(io::Error::other("unsafe tenant runtime directory"));
        }
        let marker = runtime.join("draining");
        let marked = match fs::symlink_metadata(&marker) {
            Ok(metadata) => {
                if !metadata.file_type().is_file()
                    || metadata.uid() != 0
                    || metadata.nlink() != 1
                    || metadata.mode() & 0o022 != 0
                {
                    return Err(io::Error::other("unsafe tenant drain marker"));
                }
                true
            }
            Err(error) if error.kind() == io::ErrorKind::NotFound => false,
            Err(error) => return Err(error),
        };
        let state = Path::new("/var/lib/t4panel-lifecycle").join(format!("{}.json", self.bot));
        Ok(marked || crate::lifecycle_state::blocks(&state, &self.bot, 0)?)
    }

    pub(crate) fn report(
        &self,
        running: bool,
        is_draining: bool,
        enabled: bool,
        revision: Option<&str>,
    ) -> io::Result<()> {
        let current = now()?;
        let paused = is_draining && !running;
        let active = running || self.state.running;
        let data = json!({"bot":self.bot,"observedAt":current,"lastStart":self.state.last_start,
            "lastFinish":self.state.last_finish,"exitCode":self.state.exit_code,"running":active,
            "trackedRunning":self.state.running,"draining":is_draining,"paused":paused,
            "activity":if self.write_fault { "state_error" } else { activity(active, self.ownership_known, is_draining, paused, enabled, self.pending_minute.is_some()) },
            "queuedSince":self.pending_minute.map(|minute| minute.saturating_mul(60)),
            "enabled":enabled,"rosterRevision":revision,
            "attempts":self.state.attempts,"succeeded":self.state.succeeded,"failed":self.state.failed,
            "skippedOrExit75":self.state.skipped_or_exit_75,"overlapSkips":self.state.overlap_skips,
            "capacitySkips":self.state.capacity_skips,"capacityCoalesced":self.state.capacity_coalesced,
            "interrupted":self.state.interrupted});
        let path = status_path(&self.bot);
        let temp = path.with_extension(format!("tmp.{}", std::process::id()));
        let mut file = OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .mode(0o640)
            .open(&temp)?;
        writeln!(file, "{data}")?;
        fs::rename(temp, path)
    }

    fn save(&self) -> io::Result<()> {
        self.state.save(&state_path(&self.bot))
    }
}

fn status_path(bot: &str) -> PathBuf {
    Path::new(STATUS_ROOT).join(format!("{bot}.json"))
}
fn state_path(bot: &str) -> PathBuf {
    Path::new(STATE_ROOT).join(format!("{bot}.json"))
}
fn now() -> io::Result<u64> {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .map_err(io::Error::other)
}
fn activity(
    running: bool,
    known: bool,
    draining: bool,
    paused: bool,
    enabled: bool,
    waiting: bool,
) -> &'static str {
    if running && (!enabled || draining) {
        "draining"
    } else if !enabled {
        "disabled"
    } else if running {
        "running"
    } else if paused {
        "paused"
    } else if waiting {
        "waiting"
    } else if known {
        "idle"
    } else {
        "unknown"
    }
}

#[cfg(test)]
#[path = "scheduler_job_tests.rs"]
mod tests;

#[path = "scheduler_job_commit.rs"]
mod scheduler_job_commit;
