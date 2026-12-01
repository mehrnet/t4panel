//! Reconcile scheduler membership without taking healthy peers down.
use crate::{scheduler_config, scheduler_job::Job};
use std::{
    collections::{HashMap, HashSet},
    io,
    path::Path,
};

fn restore_removed(
    jobs: &mut Vec<Job>,
    enabled: &HashSet<String>,
    unavailable: &mut HashSet<String>,
    minute: u64,
) {
    let restored = unavailable
        .iter()
        .filter(|bot| !enabled.contains(*bot))
        .cloned()
        .collect::<Vec<_>>();
    for bot in restored {
        if jobs.iter().any(|job| job.bot == bot) {
            unavailable.remove(&bot);
            continue;
        }
        if let Ok(mut job) = Job::new(bot.clone(), minute) {
            job.enabled = false;
            jobs.push(job);
            unavailable.remove(&bot);
        }
    }
}

fn retire_jobs(
    previous: HashMap<String, Job>,
    reconciled: &mut Vec<Job>,
    current: u64,
    revisions: &HashMap<String, String>,
) {
    let mut retired = previous.into_values().collect::<Vec<_>>();
    retired.sort_by(|left, right| left.bot.cmp(&right.bot));
    for mut job in retired {
        job.enabled = false;
        if !job.cancel_pending() {
            reconciled.push(job);
            continue;
        }
        if job.poll(current).unwrap_or_else(|error| {
            eprintln!("scheduler retirement check failed for {}: {error}", job.bot);
            true
        }) {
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
}

fn reconcile_roster(
    jobs: &mut Vec<Job>,
    bots: Vec<String>,
    current_minute: u64,
    current: u64,
    revisions: &HashMap<String, String>,
    unavailable_bots: &mut HashSet<String>,
) -> usize {
    let enabled = bots.iter().cloned().collect::<HashSet<_>>();
    // A disabled revision may be a repeated request after prior retirement,
    // or a request observed after a restart. Recreate it only to acknowledge
    // and drain it; never add it to the enabled roster.
    unavailable_bots.extend(
        revisions
            .keys()
            .filter(|bot| !enabled.contains(*bot))
            .cloned(),
    );
    restore_removed(jobs, &enabled, unavailable_bots, current_minute);
    let mut previous = jobs
        .drain(..)
        .map(|job| (job.bot.clone(), job))
        .collect::<HashMap<_, _>>();
    let mut reconciled = Vec::with_capacity(enabled.len() + previous.len());
    for bot in bots {
        let mut job = match previous.remove(&bot) {
            Some(job) => job,
            None => match Job::new(bot.clone(), current_minute) {
                Ok(job) => job,
                Err(error) => {
                    if unavailable_bots.insert(bot.clone()) {
                        eprintln!("scheduler initialization failed for {bot}: {error}");
                    }
                    continue;
                }
            },
        };
        unavailable_bots.remove(&job.bot);
        job.enabled = true;
        reconciled.push(job);
    }
    retire_jobs(previous, &mut reconciled, current, revisions);
    *jobs = reconciled;
    unavailable_bots.len()
}

pub(crate) fn refresh(
    jobs: &mut Vec<Job>,
    current_minute: u64,
    current: u64,
    unavailable_bots: &mut HashSet<String>,
    drain_faults: &mut HashSet<String>,
) -> io::Result<(usize, HashMap<String, String>)> {
    let (roster, revisions) =
        scheduler_config::snapshot(Path::new("/etc/t4panel-scheduler/bots.json"))?;
    let unavailable = reconcile_roster(
        jobs,
        roster,
        current_minute,
        current,
        &revisions,
        unavailable_bots,
    );
    let present = jobs
        .iter()
        .map(|job| job.bot.as_str())
        .collect::<HashSet<_>>();
    drain_faults.retain(|bot| present.contains(bot.as_str()));
    Ok((unavailable, revisions))
}

pub(crate) fn refresh_durable(
    jobs: &mut Vec<Job>,
    current_minute: u64,
    current: u64,
    unavailable_bots: &mut HashSet<String>,
    drain_faults: &mut HashSet<String>,
    journal: &Path,
    recorded: &mut HashSet<String>,
) -> io::Result<(usize, HashMap<String, String>)> {
    let result = refresh(
        jobs,
        current_minute,
        current,
        unavailable_bots,
        drain_faults,
    )?;
    // Record all tracked bots before any new dispatch. If the process dies
    // after a roster removal, a surviving runner remains reserved at restart.
    let mut required = unavailable_bots.clone();
    required.extend(jobs.iter().map(|job| job.bot.clone()));
    if *recorded != required {
        crate::scheduler_faults::save(journal, &required)?;
        *recorded = required;
    }
    Ok(result)
}

pub(crate) struct Faults {
    unavailable: HashSet<String>,
    recorded: HashSet<String>,
    journal: std::path::PathBuf,
    pub drain: HashSet<String>,
}

impl Faults {
    pub(crate) fn load(journal: std::path::PathBuf) -> io::Result<Self> {
        let recorded = crate::scheduler_faults::load(&journal)?;
        Ok(Self {
            unavailable: recorded.clone(),
            recorded,
            journal,
            drain: HashSet::new(),
        })
    }

    pub(crate) fn refresh(
        &mut self,
        jobs: &mut Vec<Job>,
        minute: u64,
        now: u64,
    ) -> io::Result<(usize, HashMap<String, String>)> {
        refresh_durable(
            jobs,
            minute,
            now,
            &mut self.unavailable,
            &mut self.drain,
            &self.journal,
            &mut self.recorded,
        )
    }
}
