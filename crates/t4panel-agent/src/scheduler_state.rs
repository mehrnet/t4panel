//! Bounded, root-owned accounting for one tenant's scheduler history.
use serde::{Deserialize, Serialize};
use std::{
    fs::{self, OpenOptions},
    io::{self, Read, Write},
    os::unix::fs::OpenOptionsExt,
    path::Path,
};

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub(crate) struct State {
    pub attempts: u64,
    pub succeeded: u64,
    pub failed: u64,
    pub skipped_or_exit_75: u64,
    pub overlap_skips: u64,
    pub capacity_skips: u64,
    #[serde(skip_serializing_if = "is_zero")]
    pub capacity_coalesced: u64,
    pub interrupted: u64,
    pub last_start: Option<u64>,
    pub last_finish: Option<u64>,
    pub exit_code: Option<i32>,
    pub running: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pending_minute: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub capacity_counted_through: Option<u64>,
}

fn is_zero(value: &u64) -> bool {
    *value == 0
}

impl State {
    pub fn load(path: &Path) -> io::Result<Self> {
        let file = match fs::File::open(path) {
            Ok(file) => file,
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Self::default()),
            Err(e) => return Err(e),
        };
        let mut bytes = Vec::new();
        file.take(4097).read_to_end(&mut bytes)?;
        if bytes.len() > 4096 {
            return Err(io::Error::other("scheduler state too large"));
        }
        let state: Self = serde_json::from_slice(&bytes).map_err(io::Error::other)?;
        if (state.running && state.pending_minute.is_some())
            || (state.pending_minute.is_none() && state.capacity_counted_through.is_some())
            || state
                .capacity_counted_through
                .zip(state.pending_minute)
                .is_some_and(|(counted, pending)| counted < pending)
        {
            return Err(io::Error::other(
                "scheduler state cannot be running and pending",
            ));
        }
        Ok(state)
    }
    pub fn save(&self, path: &Path) -> io::Result<()> {
        self.persist(path, true)
    }
    pub fn save_transient(&self, path: &Path) -> io::Result<()> {
        self.persist(path, false)
    }
    fn persist(&self, path: &Path, durable: bool) -> io::Result<()> {
        let tmp = path.with_extension(format!("tmp.{}", std::process::id()));
        let mut file = OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .mode(0o600)
            .open(&tmp)?;
        serde_json::to_writer(&mut file, self).map_err(io::Error::other)?;
        file.write_all(b"\n")?;
        if durable {
            file.sync_all()?;
        }
        fs::rename(&tmp, path)?;
        if durable {
            fs::File::open(
                path.parent()
                    .ok_or_else(|| io::Error::other("missing state directory"))?,
            )?
            .sync_all()?;
        }
        Ok(())
    }
    pub fn recover(&mut self) {
        if self.running {
            self.running = false;
            self.interrupted = self.interrupted.saturating_add(1);
        }
    }
    pub fn start(&mut self, now: u64) {
        self.attempts = self.attempts.saturating_add(1);
        self.last_start = Some(now);
        self.last_finish = None;
        self.exit_code = None;
        self.running = true;
    }
    pub fn finish(&mut self, now: u64, code: Option<i32>) {
        self.running = false;
        self.last_finish = Some(now);
        self.exit_code = code;
        match code {
            Some(0) => self.succeeded = self.succeeded.saturating_add(1),
            Some(75) => self.skipped_or_exit_75 = self.skipped_or_exit_75.saturating_add(1),
            _ => self.failed = self.failed.saturating_add(1),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn persists_counts_and_marks_interrupted_runs() {
        let dir = std::env::temp_dir().join(format!("t4-state-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let path = dir.join("state.json");
        let mut state = State::load(&path).unwrap();
        state.start(10);
        state.finish(11, Some(0));
        state.start(20);
        state.finish(21, Some(75));
        state.start(30);
        state.finish(31, Some(1));
        state.start(40);
        state.capacity_skips = state.capacity_skips.saturating_add(1);
        state.save(&path).unwrap();
        let mut restored = State::load(&path).unwrap();
        restored.recover();
        assert_eq!(
            (
                restored.attempts,
                restored.succeeded,
                restored.failed,
                restored.skipped_or_exit_75,
                restored.interrupted,
                restored.capacity_skips
            ),
            (4, 1, 1, 1, 1, 1)
        );
        assert!(!restored.running);
        fs::write(&path, "not json").unwrap();
        assert!(State::load(&path).is_err());
        fs::write(&path, vec![b'x'; 4097]).unwrap();
        assert!(State::load(&path).is_err());
        fs::remove_dir_all(dir).unwrap();
    }
}
