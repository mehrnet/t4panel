//! Shared scheduler pilot. The only enabled job is the authorized test bot.
use crate::scheduler_state::State;
use rustix::fs::{FlockOperation, Mode, OFlags, flock, open};
use serde_json::json;
use std::{
    fs::{self, OpenOptions},
    io::{self, Write},
    os::fd::AsFd,
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::Path,
    process::{Child, Command, Stdio},
    thread,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

const BOT: &str = "8863203143";
const STATUS: &str = "/run/t4panel-scheduler/8863203143.json";
const RUNNER: &str = "/etc/t4panel-pizza-pilot/run-cron.sh";
const STATE: &str = "/var/lib/t4panel-scheduler/8863203143.json";
const DRAIN: &str = "/run/t4panel-runtime/8863203143/draining";
const LOCK: &str = "/run/lock/t4panel-8863203143-php.lock";
const LIFECYCLE: &str = "/var/lib/t4panel-lifecycle/8863203143.json";

fn minute(seconds: u64) -> u64 {
    seconds / 60
}
fn due(last_minute: &mut u64, seconds: u64, running: bool) -> bool {
    let current = minute(seconds);
    if current <= *last_minute {
        return false;
    }
    *last_minute = current;
    !running
}
fn now() -> io::Result<u64> {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .map_err(io::Error::other)
}
fn draining() -> io::Result<bool> {
    let path = Path::new(DRAIN);
    let marker = match fs::symlink_metadata(path) {
        Ok(metadata) => {
            if !metadata.file_type().is_file()
                || metadata.uid() != 0
                || metadata.nlink() != 1
                || metadata.mode() & 0o022 != 0
            {
                return Err(io::Error::other("unsafe bot drain marker"));
            }
            true
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => false,
        Err(error) => return Err(error),
    };
    let state = std::env::var_os("T4PANEL_SCHEDULER_LIFECYCLE_STATE")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| Path::new(LIFECYCLE).to_path_buf());
    Ok(marker || crate::lifecycle_state::blocks(&state, BOT, 0)?)
}
fn runner_busy() -> io::Result<bool> {
    let configured = std::env::var_os("T4PANEL_SCHEDULER_LOCK");
    let path = configured
        .as_deref()
        .map(Path::new)
        .unwrap_or(Path::new(LOCK));
    let parent = path
        .parent()
        .ok_or_else(|| io::Error::other("scheduler lock has no parent"))?;
    let directory = fs::symlink_metadata(parent)?;
    let directory_mode = directory.mode() & 0o7777;
    if !directory.is_dir()
        || directory.uid() != 0
        || (directory_mode & 0o022 != 0 && directory_mode & 0o1000 == 0)
    {
        return Err(io::Error::other("unsafe scheduler runtime directory"));
    }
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
        || metadata.mode() & 0o022 != 0
    {
        return Err(io::Error::other("unsafe scheduler runner lock"));
    }
    match flock(&file, FlockOperation::NonBlockingLockExclusive) {
        Ok(()) => {
            flock(file.as_fd(), FlockOperation::Unlock).map_err(io::Error::from)?;
            Ok(false)
        }
        Err(error) if error == rustix::io::Errno::WOULDBLOCK => Ok(true),
        Err(error) => Err(io::Error::from(error)),
    }
}
fn activity(running: bool, ownership_known: bool, is_draining: bool, paused: bool) -> &'static str {
    if running && is_draining {
        "draining"
    } else if running {
        "running"
    } else if paused {
        "paused"
    } else if ownership_known {
        "idle"
    } else {
        "unknown"
    }
}
fn report(
    state: &State,
    ownership_known: bool,
    is_draining: bool,
    runner_active: bool,
) -> io::Result<()> {
    let running = state.running || runner_active;
    let paused = is_draining && !running;
    let data = json!({"bot":BOT,"observedAt":now()?,"lastStart":state.last_start,"lastFinish":state.last_finish,"exitCode":state.exit_code,"running":running,"trackedRunning":state.running,"draining":is_draining,"paused":paused,"activity":activity(running, ownership_known, is_draining, paused),"attempts":state.attempts,"succeeded":state.succeeded,"failed":state.failed,"skippedOrExit75":state.skipped_or_exit_75,"overlapSkips":state.overlap_skips,"interrupted":state.interrupted});
    let temp = format!("{STATUS}.{}", std::process::id());
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o640)
        .open(&temp)?;
    writeln!(file, "{data}")?;
    file.sync_all()?;
    fs::rename(temp, STATUS)
}
fn start() -> io::Result<Child> {
    Command::new("/usr/sbin/runuser")
        .args([
            "-u",
            "t4pilot886320",
            "--preserve-environment",
            "--",
            RUNNER,
        ])
        .current_dir("/t4panel/8863203143")
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .env("BOTSAZ_INSTANCE_DIR", "/t4panel/8863203143")
        .env("BOTSAZ_RELEASE_DIR", "/t4panel/8863203143")
        .env("BOTSAZ_TENANT_ROOT", "/t4panel")
        .env("BOTSAZ_LOCAL_TELEGRAM", "1")
        .env("T4PANEL_SCHEDULER", "1")
        .stdin(Stdio::null())
        .spawn()
}
pub(crate) fn run() -> io::Result<()> {
    let mut last_minute = minute(now()?);
    let path = Path::new(STATE);
    let mut state = State::load(path)?;
    state.recover();
    state.save(path)?;
    let mut child: Option<Child> = None;
    let mut ownership_known = false;
    loop {
        let current = now()?;
        if let Some(process) = &mut child
            && let Some(status) = process.try_wait()?
        {
            state.finish(current, status.code());
            state.save(path)?;
            if status.success() {
                ownership_known = true;
            }
            child = None;
        }
        let runner_active = runner_busy()?;
        let running = child.is_some() || runner_active;
        if running && minute(current) > last_minute {
            state.overlap_skips = state.overlap_skips.saturating_add(1);
            state.save(path)?;
        }
        let is_draining = draining()?;
        if !is_draining && due(&mut last_minute, current, running) {
            match start() {
                Ok(process) => {
                    child = Some(process);
                    state.start(current);
                    state.save(path)?;
                }
                Err(error) => {
                    eprintln!("scheduler spawn failed: {error}");
                    state.start(current);
                    state.finish(current, Some(-1));
                    state.save(path)?;
                }
            }
        }
        report(&state, ownership_known, is_draining, runner_active)?;
        thread::sleep(Duration::from_secs(1));
    }
}

#[cfg(test)]
mod tests {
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
    fn skips_overlaps_and_does_not_repeat_after_clock_moves_back() {
        let mut last = 10;
        assert!(!due(&mut last, 659, false));
        assert!(!due(&mut last, 660, true));
        assert!(!due(&mut last, 661, false));
        assert!(!due(&mut last, 500, false));
        assert!(due(&mut last, 720, false));
        assert!(!due(&mut last, 720, false));
    }
}
