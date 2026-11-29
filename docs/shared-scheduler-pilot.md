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
Run `sh scripts/test-scheduler-container.sh` to rehearse a scheduler process
restart with a surviving disposable cron and check that the next tick cannot
overlap it. The container has no network and does not run bot code.
This test exercises process restart and locking, but does not exercise systemd
stop/restart, a real PHP process, or the live handoff and rollback.
`sh scripts/test-scheduler-systemd.sh` separately verifies the user systemd
manager's `KillMode=process` restart behavior with disposable sleep processes;
it does not exercise the production unit or its sandbox.

Do not enable this unit on Pizza yet. A separate shared-scheduler PHP version
helper has disposable tests and refuses to switch while the legacy timer or
service is active. It must be installed together with the scheduler cutover.
The root service and its child identity, shutdown/restart behavior,
lock handling across restarts, UTC timing, and rollback need a full integration
rehearsal on disposable infrastructure. The current implementation is a pilot,
not a dynamic multi-tenant registry or a durable command system. PHP and webhook
still use per-bot units. No other bot is in scope.
