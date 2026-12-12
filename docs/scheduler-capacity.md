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

The original scheduler polled children once per second, which could add up to
one second between a short job finishing and a waiting job being dispatched.

A read-only process check before the later upgrade showed that `pizza-next`'s
scheduler used the earlier `02816b3` executable, even though its agent had
been upgraded.
[Run 48935799065](https://github.com/mehrnet/t4panel/actions/runs/48935799065)
used the exact checksum-verified running scheduler artifact and the same
fixture. First-start to last-completion times were 4.96, 12.96 and 25.20
seconds for 10, 25 and 50 bots. CPU time from scheduler startup through
completion was 1.08, 2.83 and 5.62 seconds; peak container memory including
setup was about 55–58 MiB. All first runs completed, observed concurrency
peaked at four, and no capacity skips or coalesced ticks were recorded. CI
runner variation means this is not a controlled comparison of the two
executables or a measurement on `pizza-next` itself.

The `824b603` candidate temporarily polls every 250 ms when a backlogged queue
has recently made progress, returning to one-second polling after three seconds
without progress. The worker limit and persisted scheduling state are unchanged.
In [run 48937829738](https://github.com/mehrnet/t4panel/actions/runs/48937829738),
three alternating 50-bot trials per executable on the same limited runner
compared the exact installed `02816b3` and candidate binaries. Median time from
first start to last completion fell from 25.53 to 16.63 seconds; median p95
first-start spread fell from 22.50 to 14.41 seconds. Median measured container
CPU during that window was 5.61 versus 5.53 seconds, and peak container memory
including setup was 58.2 versus 58.5 MB. No capacity skips or coalescing were
reported. These are short synthetic observations, not scheduler-only CPU,
production hardware measurements, or evidence of a safe tenant count.

Full [CI run 48935557523](https://github.com/mehrnet/t4panel/actions/runs/48935557523)
passed for the candidate. Exact-binary scheduler upgrade and rollback rehearsals
against both the running scheduler and agent baselines passed in
[run 48937873610](https://github.com/mehrnet/t4panel/actions/runs/48937873610)
and [run 48937876722](https://github.com/mehrnet/t4panel/actions/runs/48937876722).
They retained surviving cron locks across both switches and fenced a detached
cron descendant while a peer continued. The candidate agent and scheduler were
subsequently installed on the two-test-bot `pizza-next` zone. The live switch
is not a crash-recoverable installer, and does not prove real workload capacity
or customer migration readiness.

## Scheduled PHP and MariaDB

The `php-mariadb` workload uses real PHP 8.2 CLI processes and a local
MariaDB instance in the same constrained container. Each synthetic tenant
connects as its own Unix identity and processes 32 of 512 subscription rows
in one transaction. The fixture checks that the committed updates and
corresponding inserts agree for every tenant. Time starts at the first PHP
job. Peak memory includes MariaDB and fixture setup.

| Tenants | First start to last finish | P95 time inside PHP job | Peak container MiB |
| ---: | ---: | ---: | ---: |
| 10 | 0.88 s | 14.7 ms | 250.5 |
| 25 | 2.95 s | 60.4 ms | 255.0 |
| 50 | 5.60 s | 57.4 ms | 264.7 |

All batches completed with four worker slots, zero capacity skips and zero
coalesced ticks. The installed `824b603` scheduler ran in a network-isolated
container with two vCPUs and 1 GiB RAM. These are first-batch observations.
The Docker fixture disables per-job cgroup tracking and output capture. Mixed
webhook traffic, production bot code, Telegram round trips, recurring load
and log collection overhead still need separate measurements.
[Capacity run 49032385504](https://github.com/mehrnet/t4panel/actions/runs/49032385504)
