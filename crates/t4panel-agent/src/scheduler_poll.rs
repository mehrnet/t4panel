//! Per-bot scheduler fault accounting.
use crate::scheduler_job::Job;
use std::{collections::HashSet, io};

pub(crate) fn poll(
    jobs: &mut [Job],
    current: u64,
    previous: &mut HashSet<String>,
) -> Vec<Option<bool>> {
    let mut active = Vec::with_capacity(jobs.len());
    let mut failures = HashSet::new();
    for job in jobs {
        match job.poll(current) {
            Ok(running) => active.push(Some(running)),
            Err(error) => {
                if !previous.contains(&job.bot) {
                    eprintln!("scheduler poll failed for {}: {error}", job.bot);
                }
                failures.insert(job.bot.clone());
                active.push(None);
            }
        }
    }
    *previous = failures;
    active
}

pub(crate) fn draining(job: &Job, failures: &mut HashSet<String>) -> io::Result<bool> {
    match job.draining() {
        Ok(draining) => {
            failures.remove(&job.bot);
            Ok(draining)
        }
        Err(error) => {
            if failures.insert(job.bot.clone()) {
                eprintln!("scheduler drain check failed for {}: {error}", job.bot);
            }
            Err(error)
        }
    }
}

pub(crate) fn occupied_slots(active: &[Option<bool>], unavailable: usize) -> usize {
    unavailable.saturating_add(
        active
            .iter()
            .filter(|running| **running != Some(false))
            .count(),
    )
}
