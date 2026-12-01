//! Bounded shared UTC-minute scheduler for the root-owned tenant roster.
use crate::scheduler_job::Job;
use rustix::fs::{FlockOperation, Mode, OFlags, flock, open};
use std::{
    collections::{HashMap, HashSet},
    fs::{self, File},
    io,
    os::unix::fs::MetadataExt,
    path::Path,
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

const STATUS_ROOT: &str = "/run/t4panel-scheduler";
const STATE_ROOT: &str = "/var/lib/t4panel-scheduler";
const MAX_CONCURRENT: usize = 4;
const STATUS_INTERVAL: Duration = Duration::from_secs(5);
const ROSTER_REFRESH: Duration = Duration::from_secs(5);

fn minute(seconds: u64) -> u64 {
    seconds / 60
}
fn now() -> io::Result<u64> {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs())
        .map_err(io::Error::other)
}
fn validate_directory(path: &Path) -> io::Result<()> {
    let metadata = fs::symlink_metadata(path)?;
    if !metadata.is_dir() || metadata.uid() != 0 || metadata.mode() & 0o022 != 0 {
        return Err(io::Error::other("unsafe scheduler data directory"));
    }
    Ok(())
}

fn singleton_lock() -> io::Result<File> {
    let path = Path::new(STATUS_ROOT).join("scheduler.lock");
    let descriptor = open(
        path,
        OFlags::RDWR | OFlags::CREATE | OFlags::NOFOLLOW | OFlags::CLOEXEC,
        Mode::RUSR | Mode::WUSR | Mode::RGRP,
    )
    .map_err(io::Error::from)?;
    let file = File::from(descriptor);
    let metadata = file.metadata()?;
    if !metadata.is_file()
        || metadata.uid() != 0
        || metadata.nlink() != 1
        || metadata.mode() & 0o022 != 0
    {
        return Err(io::Error::other("unsafe scheduler singleton lock"));
    }
    flock(&file, FlockOperation::NonBlockingLockExclusive).map_err(|error| {
        if error == rustix::io::Errno::WOULDBLOCK {
            io::Error::new(io::ErrorKind::AlreadyExists, "scheduler is already active")
        } else {
            io::Error::from(error)
        }
    })?;
    Ok(file)
}

fn dispatch_due(
    jobs: &mut [Job],
    active: &mut [Option<bool>],
    current: u64,
    current_minute: u64,
    cursor: usize,
    unavailable: usize,
    drain_faults: &mut HashSet<String>,
) {
    // Unknown ownership may hide an active process, so reserve a slot for it.
    let mut active_count = crate::scheduler_poll::occupied_slots(active, unavailable);
    for offset in 0..jobs.len() {
        let index = (cursor + offset) % jobs.len();
        if !jobs[index].enabled {
            jobs[index].last_minute = current_minute;
            continue;
        }
        if current_minute <= jobs[index].last_minute {
            continue;
        }
        let Some(running) = active[index] else {
            continue;
        };
        if running {
            jobs[index].skipped(current_minute, true);
        } else if match crate::scheduler_poll::draining(&jobs[index], drain_faults) {
            Ok(draining) => draining,
            Err(_) => {
                active[index] = None;
                active_count += 1;
                continue;
            }
        } {
            jobs[index].skipped(current_minute, false);
        } else if active_count >= MAX_CONCURRENT {
            jobs[index].capacity_skipped(current_minute);
        } else {
            jobs[index].start(current_minute, current);
            active[index] = Some(true);
            active_count += 1;
        }
    }
}

fn report_all(
    jobs: &[Job],
    active: &[Option<bool>],
    revisions: &HashMap<String, String>,
    drain_faults: &mut HashSet<String>,
) {
    for (index, job) in jobs.iter().enumerate() {
        let Some(running) = active[index] else {
            continue;
        };
        let draining = match crate::scheduler_poll::draining(job, drain_faults) {
            Ok(draining) => draining,
            Err(_) => continue,
        };
        if let Err(error) = job.report(
            running,
            draining,
            job.enabled,
            revisions.get(&job.bot).map(String::as_str),
        ) {
            eprintln!("scheduler report failed for {}: {error}", job.bot);
        }
    }
}

pub(crate) fn run() -> io::Result<()> {
    validate_directory(Path::new(STATUS_ROOT))?;
    validate_directory(Path::new(STATE_ROOT))?;
    let _singleton = singleton_lock()?;
    let mut current = now()?;
    let mut jobs = Vec::new();
    let mut last_minute = minute(current);
    let mut cursor = 0;
    let mut next_report = Instant::now();
    let mut next_roster_refresh = Instant::now();
    let mut revisions = HashMap::new();
    let mut unavailable = 0;
    let journal = Path::new(STATE_ROOT).join("fault-reservations.json");
    let mut unavailable_bots = crate::scheduler_faults::load(&journal)?;
    let mut poll_faults = HashSet::new();
    let mut drain_faults: HashSet<String> = HashSet::new();
    loop {
        current = now()?;
        let current_minute = minute(current);
        if Instant::now() >= next_roster_refresh {
            let previous_faults = unavailable_bots.clone();
            (unavailable, revisions) = crate::scheduler_reconcile::refresh(
                &mut jobs,
                current_minute,
                current,
                &mut unavailable_bots,
                &mut drain_faults,
            )?;
            if unavailable_bots != previous_faults {
                crate::scheduler_faults::save(&journal, &unavailable_bots)?;
            }
            next_roster_refresh = Instant::now() + ROSTER_REFRESH;
        }
        if current_minute > last_minute {
            last_minute = current_minute;
            if !jobs.is_empty() {
                cursor = (cursor + 1) % jobs.len();
            }
        }
        let mut active = crate::scheduler_poll::poll(&mut jobs, current, &mut poll_faults);
        dispatch_due(
            &mut jobs,
            &mut active,
            current,
            current_minute,
            cursor,
            unavailable,
            &mut drain_faults,
        );
        if Instant::now() >= next_report {
            report_all(&jobs, &active, &revisions, &mut drain_faults);
            next_report = Instant::now() + STATUS_INTERVAL;
        }
        thread::sleep(Duration::from_secs(1));
    }
}

#[cfg(test)]
#[path = "scheduler_tests.rs"]
mod tests;
