//! Temporarily poll more often when a busy queue is making progress.
use crate::scheduler_job::Job;
use std::{
    thread,
    time::{Duration, Instant},
};

const NORMAL: Duration = Duration::from_secs(1);
const FAST: Duration = Duration::from_millis(250);
const FAST_WINDOW: Duration = Duration::from_secs(3);

pub(crate) struct Cadence {
    previous_active: usize,
    fast_until: Instant,
}

impl Cadence {
    pub(crate) fn new(now: Instant) -> Self {
        Self {
            previous_active: 0,
            fast_until: now,
        }
    }

    pub(crate) fn sleep(
        &mut self,
        jobs: &[Job],
        active: &[Option<bool>],
        before: usize,
        unavailable: usize,
    ) {
        let after = crate::scheduler_poll::occupied_slots(active, unavailable);
        let pending = jobs
            .iter()
            .any(|job| job.enabled && job.pending_minute.is_some());
        thread::sleep(self.delay(before, after, pending, Instant::now()));
    }

    pub(crate) fn delay(
        &mut self,
        before_dispatch: usize,
        after_dispatch: usize,
        pending: bool,
        now: Instant,
    ) -> Duration {
        if before_dispatch != self.previous_active || after_dispatch != before_dispatch {
            self.fast_until = now + FAST_WINDOW;
        }
        self.previous_active = after_dispatch;
        if pending && after_dispatch > 0 && now < self.fast_until {
            FAST
        } else {
            NORMAL
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accelerates_only_a_backlogged_queue_after_progress() {
        let start = Instant::now();
        let mut cadence = Cadence::new(start);
        assert_eq!(cadence.delay(0, 0, false, start), NORMAL);
        assert_eq!(cadence.delay(0, 4, true, start), FAST);
        assert_eq!(
            cadence.delay(4, 4, true, start + Duration::from_secs(2)),
            FAST
        );
        assert_eq!(
            cadence.delay(4, 4, true, start + Duration::from_secs(4)),
            NORMAL
        );
        assert_eq!(
            cadence.delay(4, 4, true, start + Duration::from_secs(600)),
            NORMAL
        );
        assert_eq!(
            cadence.delay(3, 4, true, start + Duration::from_secs(601)),
            FAST
        );
        assert_eq!(
            cadence.delay(4, 4, false, start + Duration::from_secs(602)),
            NORMAL
        );
        assert_eq!(
            cadence.delay(0, 0, true, start + Duration::from_secs(603)),
            NORMAL
        );
    }
}
