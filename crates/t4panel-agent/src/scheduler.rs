//! Shared scheduler pilot. The only enabled job is the authorized test bot.
use crate::scheduler_state::State;
use serde_json::json;
use std::{
    fs::{self, OpenOptions},
    io::{self, Write},
    os::unix::fs::OpenOptionsExt,
    path::Path,
    process::{Child, Command, Stdio},
    thread,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

const BOT: &str = "8863203143";
const STATUS: &str = "/run/t4panel-scheduler/8863203143.json";
const RUNNER: &str = "/etc/t4panel-pizza-pilot/run-cron.sh";
const STATE: &str = "/var/lib/t4panel-scheduler/8863203143.json";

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
fn report(state: &State, ownership_known: bool) -> io::Result<()> {
    let activity = if state.running {
        "running"
    } else if ownership_known {
        "idle"
    } else {
        "unknown"
    };
    let data = json!({"bot":BOT,"observedAt":now()?,"lastStart":state.last_start,"lastFinish":state.last_finish,"exitCode":state.exit_code,"running":state.running,"activity":activity,"attempts":state.attempts,"succeeded":state.succeeded,"failed":state.failed,"skippedOrExit75":state.skipped_or_exit_75,"overlapSkips":state.overlap_skips,"interrupted":state.interrupted});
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
        if child.is_some() && minute(current) > last_minute {
            state.overlap_skips = state.overlap_skips.saturating_add(1);
            state.save(path)?;
        }
        if due(&mut last_minute, current, child.is_some()) {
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
        report(&state, ownership_known)?;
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
