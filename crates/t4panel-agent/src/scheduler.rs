//! Bounded shared UTC-minute scheduler for the root-owned tenant roster.
use crate::{scheduler_config, scheduler_job::Job};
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

const ROSTER: &str = "/etc/t4panel-scheduler/bots.json";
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

fn poll(jobs: &mut [Job], current: u64) -> io::Result<Vec<bool>> {
    let mut active = Vec::with_capacity(jobs.len());
    for job in jobs {
        match job.poll(current) {
            Ok(running) => active.push(running),
            Err(error) => {
                eprintln!("scheduler poll failed for {}: {error}", job.bot);
                return Err(error);
            }
        }
    }
    Ok(active)
}

fn dispatch_due(
    jobs: &mut [Job],
    active: &mut [bool],
    current: u64,
    current_minute: u64,
    cursor: usize,
) -> io::Result<()> {
    let mut active_count = active.iter().filter(|running| **running).count();
    for offset in 0..jobs.len() {
        let index = (cursor + offset) % jobs.len();
        if !jobs[index].enabled {
            jobs[index].last_minute = current_minute;
            continue;
        }
        if current_minute <= jobs[index].last_minute {
            continue;
        }
        if active[index] {
            jobs[index].skipped(current_minute, true);
        } else if jobs[index].draining()? {
            jobs[index].skipped(current_minute, false);
        } else if active_count >= MAX_CONCURRENT {
            jobs[index].capacity_skipped(current_minute);
        } else {
            jobs[index].start(current_minute, current);
            active[index] = true;
            active_count += 1;
        }
    }
    Ok(())
}

fn report_all(
    jobs: &[Job],
    active: &[bool],
    revisions: &HashMap<String, String>,
) -> io::Result<()> {
    for (index, job) in jobs.iter().enumerate() {
        let draining = job.draining()?;
        if let Err(error) = job.report(
            active[index],
            draining,
            job.enabled,
            revisions.get(&job.bot).map(String::as_str),
        ) {
            eprintln!("scheduler report failed for {}: {error}", job.bot);
        }
    }
    Ok(())
}

fn reconcile_roster(
    jobs: &mut Vec<Job>,
    bots: Vec<String>,
    current_minute: u64,
    current: u64,
    revisions: &HashMap<String, String>,
) -> io::Result<()> {
    let enabled = bots.iter().cloned().collect::<HashSet<_>>();
    let mut previous = jobs
        .drain(..)
        .map(|job| (job.bot.clone(), job))
        .collect::<HashMap<_, _>>();
    let mut reconciled = Vec::with_capacity(enabled.len() + previous.len());
    for bot in bots {
        let mut job = match previous.remove(&bot) {
            Some(job) => job,
            None => Job::new(bot, current_minute)?,
        };
        job.enabled = true;
        reconciled.push(job);
    }
    let mut retired = previous.into_values().collect::<Vec<_>>();
    retired.sort_by(|left, right| left.bot.cmp(&right.bot));
    for mut job in retired {
        job.enabled = false;
        if job.poll(current)? {
            reconciled.push(job);
        } else if let Err(error) = job.report(
            false,
            false,
            false,
            revisions.get(&job.bot).map(String::as_str),
        ) {
            eprintln!("scheduler report failed for disabled {}: {error}", job.bot);
        }
    }
    *jobs = reconciled;
    Ok(())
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
    loop {
        current = now()?;
        let current_minute = minute(current);
        if Instant::now() >= next_roster_refresh {
            let (roster, latest_revisions) = scheduler_config::snapshot(Path::new(ROSTER))?;
            reconcile_roster(
                &mut jobs,
                roster,
                current_minute,
                current,
                &latest_revisions,
            )?;
            revisions = latest_revisions;
            next_roster_refresh = Instant::now() + ROSTER_REFRESH;
        }
        if current_minute > last_minute {
            last_minute = current_minute;
            if !jobs.is_empty() {
                cursor = (cursor + 1) % jobs.len();
            }
        }
        let mut active = poll(&mut jobs, current)?;
        dispatch_due(&mut jobs, &mut active, current, current_minute, cursor)?;
        if Instant::now() >= next_report {
            report_all(&jobs, &active, &revisions)?;
            next_report = Instant::now() + STATUS_INTERVAL;
        }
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
    fn service_concurrency_stays_bounded() {
        assert_eq!(MAX_CONCURRENT, 4);
        assert!(STATUS_INTERVAL < Duration::from_secs(10));
    }
}
