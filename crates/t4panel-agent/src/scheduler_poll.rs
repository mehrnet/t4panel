//! Per-bot scheduler fault accounting.
use crate::scheduler_job::Job;

pub(crate) fn poll(jobs: &mut [Job], current: u64) -> Vec<Option<bool>> {
    let mut active = Vec::with_capacity(jobs.len());
    for job in jobs {
        match job.poll(current) {
            Ok(running) => active.push(Some(running)),
            Err(error) => {
                eprintln!("scheduler poll failed for {}: {error}", job.bot);
                active.push(None);
            }
        }
    }
    active
}

pub(crate) fn occupied_slots(active: &[Option<bool>], unavailable: usize) -> usize {
    unavailable.saturating_add(
        active
            .iter()
            .filter(|running| **running != Some(false))
            .count(),
    )
}
