# Shared scheduler capacity fixture

The isolated scheduler capacity workflow runs the checksum-verified agent
artifact from a successful full CI run. It creates 10, 25 and 50 disposable
bot identities in separate containers, sequentially. Every bot has a synthetic
one-second cron command and uses the existing four-worker scheduler. The
containers have no network, a two-vCPU quota, 1 GiB memory, no swap and a
512-process limit; the fixture verifies the cgroup CPU and memory settings.
All tenant trees, accounts and fake work are container-local.

The report measures first-run start spread relative to the first bot that
starts, time until the last first-run completion, observed concurrency, CPU
time and the container's peak memory including fixture setup. It also reports
scheduler capacity skips and coalesced ticks. The first-start spread is not
latency from the scheduled UTC minute, and the memory figure is not the
scheduler process's own RSS. CI host contention and filesystem performance can
change the numbers. The fixture detects overlapping runs for a single bot and
rejects a first-run concurrency above four.

Newer runs also record container CPU time from the first observed job start
until the parent detects all first completions. That window includes the
fixture's shell, cron helpers and completion polling, and its end can lag the
last completion by about one second. It is not scheduler-only CPU time.

This is a scheduler-only synthetic workload. It does not execute PHP bot code,
exercise PHP-FPM, MariaDB or Telegram, simulate incoming webhooks, measure
production-host hardware, or establish a safe number of customer bots. A
production capacity decision needs representative bot workloads, sustained
load and recovery tests on separately provisioned infrastructure. The workflow
does not contact either live zone or authorize migration.

On 2026-12-12, [run 48935000209](https://github.com/mehrnet/t4panel/actions/runs/48935000209)
measured the exact `f88f945` agent. The first-start spread and first-start to
last-completion time were approximately 3.9/4.9 seconds for 10 bots,
12.3/13.3 seconds for 25, and 24.4/25.4 seconds for 50. All completed their
first fake run, peak observed first-run concurrency was four, and the fixture
reported no capacity skips or coalesced ticks. Peak container memory including
setup was about 56 MiB in each scenario. CPU time from scheduler startup
through completion was 1.46, 3.67 and 7.34 seconds respectively. These are
single synthetic observations on one CI runner, not production capacity.

The scheduler polls children once per second, which can add up to one second
between a short job finishing and a waiting job being dispatched. A future
candidate should measure queue latency and CPU overhead together before changing
that cadence; long-running jobs must not force a permanent high-frequency poll.

A read-only process check showed that `pizza-next`'s still-running scheduler
uses the earlier `02816b3` executable, even though its agent was upgraded.
[Run 48935799065](https://github.com/mehrnet/t4panel/actions/runs/48935799065)
used the exact checksum-verified running scheduler artifact and the same
fixture. First-start to last-completion times were 4.96, 12.96 and 25.20
seconds for 10, 25 and 50 bots. CPU time from scheduler startup through
completion was 1.08, 2.83 and 5.62 seconds; peak container memory including
setup was about 55–58 MiB. All first runs completed, observed concurrency
peaked at four, and no capacity skips or coalesced ticks were recorded. CI
runner variation means this is not a controlled comparison of the two
executables or a measurement on `pizza-next` itself.
