# Shared scheduler pilot — not activated

`t4panel-agent scheduler-pilot` is an experimental shared-service entry point
with one allowlisted job: the existing cron runner for `8863203143`. It starts
that runner as the bot's existing Unix user at UTC minute boundaries. The
runner's lock prevents overlap with a version switch and another runner. A
running child causes subsequent ticks to be skipped. Backward clock movement
does not replay previously observed minutes. The process emits a short-lived
status snapshot under `/run/t4panel-scheduler/` and sends child output to the
service log. The agent and owner UI can display a fresh matching snapshot;
missing or stale snapshots are reported as unknown. Run counts and last-run
metadata are stored under `/var/lib/t4panel-scheduler/`. A restart during a
run increments a tracking-interrupted counter; it does not claim that the
surviving child failed or completed. Activity remains unknown until the new
scheduler has observed a successful run. Accounting can miss a process started
immediately before a crash, so it is not an exactly-once execution ledger.
Exit code 75 may mean the lock was busy or that
the PHP program itself returned 75; it is not classified as a success.
The scheduled runner and the selected-PHP switch share the root-owned lock at
`/run/lock/t4panel-8863203143-php.lock`. The runner holds its exclusive lock for
the complete PHP process; the scheduler probes the same lock after restart to
detect a surviving cron child and skip a due launch instead of overlapping it.
The separate `execution.lock` is shared by PHP web and CLI executions and is
drained by FPM reconciliation. When a root lifecycle manager creates the
`/run/t4panel-runtime/8863203143/draining` marker, the pilot stops launching
new jobs and reports `draining` until the runner lock is clear, then reports
`paused`. It checks the lock even while resumed, so a restart does not lose
track of an existing cron child. The lock path can be overridden only by the
root-owned service environment in the disposable CI fixture. No lifecycle
command creates or removes the marker yet; this behavior is exercised only in
the disposable CI fixture. The runner acquires the exclusive lock and checks
the drain marker again before starting PHP to close the spawn-versus-drain
race. The same deployed `run-cron.sh` wrapper is used by the legacy timer and
the shared scheduler; a legacy timer treats a drain as a clean skip, while the
shared scheduler records it as exit status 75.

Run `sh scripts/test-scheduler-container.sh` to rehearse a scheduler process
restart with a surviving disposable cron and verify that the following due
minute is skipped without launching a second child. The container has no
network and does not run bot code. This does not exercise systemd stop/restart,
a real PHP process, or the live handoff and rollback.
`sh scripts/test-scheduler-systemd.sh` separately verifies the user systemd
manager's `KillMode=process` restart behavior with disposable sleep processes;
it does not exercise the production unit or its sandbox.

The full GitHub Actions run [46453672471](https://github.com/mehrnet/t4panel/actions/runs/46453672471)
passed for candidate `2c14e7f4cc2ae65826c4ff87e5f4bf5af02de845`. Its
container rehearsal confirmed that a restarted scheduler sees a surviving
cron child holding the shared runner lock, does not launch an overlapping run,
and pauses only after the lock clears. The packaged agent artifact digest is
`sha256:8c2807a981fb8782d81b6d7a675bcf84624a7c40876c53bdd42f712ad6ae186e`.
This result does not verify the installed systemd unit's sandbox, real PHP
execution, legacy timer handoff, live webhook behavior, or Pizza deployment.

Do not enable this unit on Pizza yet. A separate shared-scheduler PHP version
helper has disposable tests and refuses to switch while the legacy timer or
service is active. It must be installed together with the scheduler cutover.
The root service and its child identity, shutdown/restart behavior,
lock handling across restarts, UTC timing, and rollback need a full integration
rehearsal on disposable infrastructure. The current implementation is a pilot,
not a dynamic multi-tenant registry or a durable command system. PHP and webhook
still use per-bot units. No other bot is in scope.
