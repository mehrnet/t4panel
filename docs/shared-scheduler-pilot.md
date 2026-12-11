# Shared scheduler candidate — staging

References to Pizza in the historical observations below mean the original
Botsaz zone, unless the new staging zone is named explicitly.

The separate `pizza-next` zone now runs the shared scheduler for both
authorized test bots. Their selected PHP 8.5 and 8.2 CLI runtimes and
bot-scoped ownership were checked after cold migration. The original Pizza
customer scheduler was not migrated. See [the staging record](new-pizza-staging.md)
for the installed versions and the remaining production-readiness gaps.

The agent now has a multi-tenant shared scheduler entry point (`scheduler`).
It reads `/etc/t4panel-scheduler/bots.json`, a root-owned document with schema
1 and a `botIds` array. The optional `revisions` map stores a random revision
for each bot whose membership has changed. Scheduler reports echo the revision
they actually read, and a control request accepts an acknowledgment only for
its own revision. Older agents reject the extended roster; install a compatible
agent before using the new roster control. The roster rejects unknown fields, duplicate or invalid
IDs, unsafe file ownership/modes, files larger than 256 KiB, and more than 2,048
tenants. `deploy/shared-scheduler/bots.example.json` is intentionally empty.
The service must not be enabled with a roster copied from an untrusted source.
Full run [46661590346](https://github.com/mehrnet/t4panel/actions/runs/46661590346)
passed for `6eabe0d1eb3f19efa4567a62e7c478266a028858`, including maximum-length
IDs and revisions in a 2,048-bot roster in both implementations. All five
downloaded artifact checksums verified; the agent archive SHA-256 is
`88ecaf328e4e5e45b1f21758153eac9a42f5affc81da9ec6fc02f6e119f51820`.
The roster can hold that many entries; this is not a throughput guarantee.

For every configured bot, the root-owned dispatcher derives the Unix identity
`t4b<botId>`, worktree `/t4panel/<botId>`, runtime marker, and shared PHP lock.
It selects one PHP entrypoint from the root-owned
`/etc/t4panel-scheduler/entrypoints/<botId>.json` document. The document has
exactly `schema`, `botId`, and a relative `path`, for example
`{"schema":1,"botId":"7654321101","path":"cronbot/run.php"}`. There is
no package-specific fallback: a missing, unsafe, or malformed document fences
that bot's runner. Configure it only while the bot's scheduler is stopped and
drained; an owner-facing editor and coordinated updates are not implemented.
The runner rejects symlinked path components, mount crossings, hard links and
paths outside the tenant's tree. It selects the CLI version from
the single active root-owned PHP-FPM pool file for that bot, so the pool
reconciler's selected PHP version is the scheduler's source of truth. The
runtime provisioner now creates the corresponding root-owned mode `0600` lock
file at `/run/lock/t4panel-<botId>-php.lock`; the root supervisor holds it
while the tenant process runs. Its close-on-exec descriptor is not inherited
by `runuser` or PHP, and the tenant cannot open or replace the lock. The CLI
bootstrap receives the tenant's worktree, runtime, local Telegram API, and
lifecycle identity.

Entrypoint selection alone does not provide per-job schedules or arguments,
or prove that a package behaves identically under CLI and FastCGI. In
particular, Faoxima can start background children; its real cron and broadcast
behavior must be rehearsed before cutover.

The newer uninstalled systemd candidate enables cgroup v2 delegation for the
single shared scheduler service. Its runner places each cron process and its
descendants in a bot-scoped subgroup before executing PHP, and holds the PHP
lock until that subgroup is empty. The scheduler, lifecycle drain, and handoff
checks also inspect a surviving subgroup if the runner dies. Startup fails if
the expected delegated service cgroup is unavailable, including for direct
invocations. An explicit `T4PANEL_SCHEDULER_CGROUP=0` retains the older
lock-only behavior for offline fixtures and must not be used in production.
The candidate does not fence Botsaz, external processes, or a privileged actor
moving processes between cgroups. It was initially installed with an empty
roster on the [new Pizza staging zone](new-pizza-staging.md); its roster now
contains the two authorized test bots. It has not been activated for customer bots.

The newer runner also checks for the known Botsaz scheduler immediately before
preparing a production cgroup, rejecting an installed or unverifiable service
even if the t4panel roster was enabled earlier. This is a conservative
per-dispatch check: service activation can race the check, it does not stop
already-dispatched work, and it cannot acknowledge a bot-scoped Botsaz drain.
It therefore does not permit the two schedulers to coexist safely for a bot.
The outstanding cooperation and recovery requirements are documented in
[Botsaz scheduler handoff](botsaz-scheduler-handoff.md).

Ticks use UTC epoch-minute boundaries. The shared process allows four active
tenant runners at once, rotates its priority through the roster each minute,
and reports overlap, drain, and capacity counters per bot. The earlier candidate
waited for a free slot within the current UTC minute and counted a tick still
waiting at the next minute as missed.
Full run [46683971722](https://github.com/mehrnet/t4panel/actions/runs/46683971722)
passed for `66e6f5fd9c389477e77d5d2895f0f63f8cb50475`, including a six-bot
short-burst test with four workers. All five downloaded checksums verified;
agent archive SHA-256:
`3e8a15ba295a090e646cfc7ef691831449bb3765827bad2f8b47b418f2a1b10c`.
Full run [46686327600](https://github.com/mehrnet/t4panel/actions/runs/46686327600)
passed for `f52b2d39c7d8a58cc953d09c4970c80a500ed1de`, including measured
process concurrency and a six-bot saturation test spanning a minute boundary.
All five downloaded checksums verified; agent archive SHA-256:
`19372fc2d7f92d77530a0ed901bea3226f1b3cc76d71ae4d0392165fbf877de1`.
The newer candidate durably saves a deferred tick and records execution intent
before spawning the runner. Full run
[46690132986](https://github.com/mehrnet/t4panel/actions/runs/46690132986)
passed for `f87ecfc60a932ab783b71ab7b5c45486f7fe95c9`; it restarted the
scheduler with two pending ticks and four surviving runners. All five
downloaded checksums verified; agent archive SHA-256:
`3a9e885abb8385b47b8318d0e3ea49b39655081e409eb2424d581ee9067c4486`.
That GitHub runner took 630 ms for 1,000 sequential durable queued-tick
commits; this is not a Pizza or production-scale measurement. The newer
candidate retains one pending tick per bot across minute boundaries and
coalesces additional due ticks, recording their count. Full run
[46695215862](https://github.com/mehrnet/t4panel/actions/runs/46695215862)
passed for `2519d53cc77c726e45042b4fea98fcf87e700aa9`, including restart and
sustained saturation. All five downloaded checksums verified; agent archive
SHA-256:
`883c8cd5cbcfa117b9211dd05fa499ea8da102a7a0aa78d5b97955d17d62ff9e`.
An interrupted launch has an uncertain outcome and is not automatically
repeated. Production rollout remains blocked on broader interruption recovery
and representative load testing. State transitions are
durable; skip counters are atomically written without per-event fsync and may
lose their latest increments after a sudden power loss.

Bot-local initialization, lock and drain-check failures are isolated in the
candidate: the affected bot is not launched or given a fresh healthy report,
and unknown ownership reserves a concurrency slot. Recurring initialization,
poll and drain errors are logged once per continuous fault. Full run
[46666030072](https://github.com/mehrnet/t4panel/actions/runs/46666030072)
passed for `3c3a32b47e995a3e7291c3fb3223169a404e9344`, including peer cron
execution during corrupt state and peer reporting during unsafe lock and drain
states. All five downloaded checksums verified; agent archive SHA-256:
`741de5a7226e4119ca346ccf8ef1ab1c15850dd31a021b3161f639d1b8554d89`.
The newer candidate durably checkpoints all tracked bot IDs before dispatch.
The first version retained removed IDs until they were reintroduced and
initialized. Full run
[46676351718](https://github.com/mehrnet/t4panel/actions/runs/46676351718)
passed for `808df874084de2e1dc949f8e727e06a575298858`, including removal and
restart with a faulted bot and a surviving peer cron. All five downloaded
checksums verified; agent archive SHA-256:
`e25d98578a061d701661840259636c083f79463f7547ee1a64e714b842c276d7`.
The newer candidate reconstructs removed, checkpointed bots and
retires them only after their runner locks report idle. Full run
[46683052008](https://github.com/mehrnet/t4panel/actions/runs/46683052008)
passed for `21907b8450d8ab5a419e818f2844d61e8bfdbc3b`, including a surviving
cron across restart and eventual retirement. All five downloaded checksums
verified; agent archive SHA-256:
`464ec7d4942752e40dc250e8ecb94eb00615d1090095d8410668607cf7a030c8`.
Malformed state remains reserved until repaired. An initialization marker makes a missing checkpoint fail
closed; a nonempty pre-existing state directory requires deliberate migration.
Full run [46680578093](https://github.com/mehrnet/t4panel/actions/runs/46680578093)
passed for `8b132665be5703f8799e102b3c3afc72d1d4fbbd`, including restart
refusal after checkpoint removal. All five downloaded checksums verified;
agent archive SHA-256:
`32a400a0fc3fb5ce5b93f1fb39e091bb8846ee88c838191c46ba7ad52d1e45f2`.
The newer source candidate requires a separate initialization seal under
`/etc/t4panel-scheduler/`. It refuses to start if the seal, state marker or
journal is missing. On a new isolated zone with the scheduler stopped and
root-owned config, runtime and empty state directories already provisioned,
`provision-scheduler-state.py --fresh-offline-zone` creates the journal and
marker, then publishes the seal last while holding the scheduler singleton
lock. It refuses to overwrite an existing seal or nonempty state. This is a
first-install operation, not a recovery command. The source also offers
`--seal-existing-offline-zone` for an explicitly stopped existing scheduler;
it validates and preserves the existing journal and marker before creating the
seal. Validation cannot prove that previously lost reservations are complete.
An interrupted provisioning or lost state requires an operator recovery
procedure. Full run [46711201028](https://github.com/mehrnet/t4panel/actions/runs/46711201028)
verified first installation, surviving cron and refusal after state-directory
loss. Full run [46714501046](https://github.com/mehrnet/t4panel/actions/runs/46714501046)
also rehearsed an existing journal and its preserved reservations under systemd,
and rejected malformed or symlinked state. Neither candidate has been installed
on the original Pizza zone. Whole-host loss, operator recovery and all handoff
interruption boundaries still need verification; the staging zone also passed
a reboot rehearsal before either test bot was migrated.

The unit reports one atomic status file per bot under
`/run/t4panel-scheduler/` every five seconds. The API accepts only a fresh
snapshot whose embedded bot ID matches the request. Long-running children hold
the same root-owned lock across scheduler restart, so a replacement process
detects them rather than starting an overlapping cron. Root-owned drain markers
and durable lifecycle states prevent new launches; a drained bot does not stop
its peers. The service and `KillMode=process` unit are packaged candidates,
not installed or active on Pizza.

Both candidate cron runners check a root-owned
`/var/lib/t4panel-lifecycle/scheduler-owner-<botId>.json` document while holding
the PHP lock. Its fields are `schema` (1), `botId`, and `owner` (`legacy`,
`shared`, or `transition`). A `transition` fences both runners. `legacy` or
`shared` permits only that runner; malformed or unsafe documents fail closed.
An absent document permits the legacy runner and fences the shared runner. The helper
`check-t4panel-scheduler-owner.py` must be installed with both runner updates;
the candidate handoff writer and recovery protocol remain to be rehearsed
with the installed legacy timer and scheduler together.

The root-only `t4panel_scheduler_handoff.py` candidate is limited to the
recorded Pizza pilot bot. Its handoff is currently disabled because matching
unit files cannot establish which settings systemd has loaded. Its intended
procedure journals the old timer state and lock mode, fences
both runners, stops and disables the old timer, waits for legacy cron to drain,
changes the shared lock mode and waits for a roster acknowledgment before
selecting shared ownership. Rollback fences both runners, drains the shared
lock, withdraws the roster entry, restores the old lock mode and timer state,
and only then finishes the journal. Interrupted operations leave a durable
`transition` owner or a journal to retry. It verifies exact hashes for both
fenced runners and the ownership guard before proceeding. The helper is an
isolated candidate and must not be used on Pizza until the real systemd
handoff's reboot recovery and the actual host's installed files and recovery
path have been verified.

A read-only Pizza inspection on 2026-12-05 found the `8863203143` legacy
timer active, but its service fragment and two drop-ins differ from the
candidate's pinned configuration. The same inspection found
`8973044179-job-1` in the active shared Botsaz scheduler's generated roster;
there was no per-bot t4panel timer for that bot and no installed shared
t4panel scheduler. A roster entry is not proof of whether a job is currently
running. These observations can become stale and are not authorization for a
cutover.

A scoped read-only check on 2026-12-08 found the timer fragment unchanged and
the test bot's service using two root-owned drop-ins. Their observed file
contents set the intended unlimited start timeout and restore the candidate's
test-tree write and legacy-path restrictions. The installed cron runner still
lacks the candidate's ownership, lifecycle and drain guards. The uninstalled
candidate recognizes only that exact file profile, checks for unexpected or
changed fragments, and rejects units that report a pending systemd reload. In
an isolated Debian 12 rehearsal, a changed drop-in left the earlier value loaded
until reload and the reload-needed flag was set. A later isolated rehearsal
restored a changed unit's contents while preserving its timestamp: systemd
still had the old settings loaded but reported `NeedDaemonReload=no`. Unit
file hashes and that flag therefore cannot attest the loaded configuration.
The candidate now refuses handoffs even when the file profile matches. The
systemd handoff fixture explicitly controls reloads and substitutes a file
check only to exercise the other handoff mechanics; it is not proof of a safe
production handoff. No live unit, runner or scheduler was changed by the
inspection. A coordinated loaded-state attestation, drain of independent
writers and a recovery path are still required.
On an isolated host with the runtime package unpacked, root can run
`python3 -B scripts/t4panel_scheduler_unit_profile.py 8863203143` for a bounded,
read-only summary. Unknown observations remain unknown, and the summary never
authorizes a handoff. Re-check the actual running services and recovery path
separately before considering any live action.

The newer candidate refuses a shared scheduler enable or a forward handoff
whenever the known `botsaz-zone-scheduler.service` is installed or its state
cannot be verified. This conservative preflight avoids relying on the absence
of a job in a regenerated file; a running Botsaz job can outlive a roster
change. It does not continuously fence the service, discover renamed or
external schedulers, or drain existing work. A coordinated, bot-scoped Botsaz
adapter and runner-level ownership fence remain necessary before coexistence
or migration on a zone where Botsaz is installed. Disabling remains available.
Rollback can be attempted, but stays fenced if recovery requires a shared
re-enable that the preflight rejects.

The candidate agent has an owner-scoped scheduler toggle at
`PUT /v1/php/{bot}/scheduler`. It forwards enable/disable through the
peer-checked root lifecycle socket. The root helper checks the durable bot
state, selected PHP pool, cron entrypoint, and scheduler service before
enabling. It also refuses while the legacy per-bot timer is active or enabled,
the legacy cron service is running, or the root-owned shared PHP lock is absent,
unsafe, or busy. These preflight rejections leave the roster unchanged, and an
unacknowledged enable rolls its roster entry back. A root-owned per-bot control
lock rejects concurrent scheduler requests for that bot so a delayed rollback
cannot undo a newer request; another bot remains independently controllable.
It serializes and atomically replaces the root-owned roster. The
scheduler reloads the roster every five seconds. Removing a bot prevents new
ticks while a current child is allowed to finish; status reports the desired
enablement and pending drain separately. The systemd unit bounds capabilities
to `CAP_DAC_READ_SEARCH`, `CAP_SETUID`, and `CAP_SETGID`, and explicitly adds
that same set to the ambient capabilities needed by the root supervisor.
Read/search access lets it validate protected bot-owned worktrees, while UID/GID
switching launches PHP as that tenant. The supervisor receives no write-bypass
capability, and the installed systemd rehearsal checks PHP has zero effective
capabilities after the identity switch.

## CI evidence and limits

The GitHub Actions container test runs the real agent scheduler and root-owned
dispatcher for the two approved test IDs, but uses fake PHP CLI executables
that write a small identity record and sleep. It checks distinct Unix users,
selected PHP 8.2 and 8.5 from separate pool configs, cross-worktree denial,
runner-lock contention, a durable stopped state, one-bot drain while its peer
continues, and restart detection of surviving child locks. It has no network
and runs no bot code. The installed systemd rehearsal below uses fake PHP
wrappers and verifies both selected versions, identity isolation, and roster
updates. It does not verify Telegram webhooks, real bot cron behavior, legacy
timer handoff/rollback, or production load. In particular, the current Pizza
lock is mode `0644`; it must be changed only during a fenced scheduler handoff
because the legacy runner may still depend on it. The new provisioner
intentionally rejects that legacy mode.

The preceding single-bot rehearsal was the full CI run
[46453672471](https://github.com/mehrnet/t4panel/actions/runs/46453672471) for
candidate `2c14e7f4cc2ae65826c4ff87e5f4bf5af02de845`. Its artifact digest was
`sha256:8c2807a981fb8782d81b6d7a675bcf84624a7c40876c53bdd42f712ad6ae186e`.
It verified restart contention for one disposable cron child only.

## Multi-tenant candidate evidence

Full GitHub Actions run
[46543087188](https://github.com/mehrnet/t4panel/actions/runs/46543087188)
passed for candidate 29450bb43356ccb0d052e17966208af949932fd0. It rehearsed
the root-owned roster with both approved test IDs, separate Unix identities
and selected PHP 8.2/8.5 wrappers, one-bot drain, restart recovery, and
cross-tenant file denial. The packaged x86_64 musl agent digest is
sha256:94a4c1658d0567b4f3b866200901e785e29b6407872c81fbbceed90cfdf22645.

The test ran in a network-disabled container with fake PHP executables; it did
not run bot code or contact either live bot. The installed systemd service
sandbox and real PHP CLI execution were not covered by this earlier run.
This candidate has not been installed or activated on Pizza.

## Installed systemd candidate evidence

Full GitHub Actions run
[46578352332](https://github.com/mehrnet/t4panel/actions/runs/46578352332)
passed for candidate `0894542c5033ca5a5f3aac9b84536d6d63a38393`. It installed
the exact packaged systemd unit on an isolated runner, exercised the unit's
capability sandbox, ran both disposable tenant crons with distinct PHP
selections, verified the PHP children had zero effective capabilities, and
checked one-bot disable/re-enable while the peer continued. The restart test
also verified that a surviving cron child is not duplicated. The x86_64 musl
agent archive digest is
`sha256:a81b101f181fac91cf96acac53110be85461821384aa2095a4309a6196092fa1`;
all four CI artifacts passed their SHA-256 manifest checks.

This was isolated CI, not a Pizza install. The fake PHP programs did not execute
Mirzabot/Faoxima or contact Telegram. Legacy timer handoff/rollback, webhook
ownership, real cron side effects and production load remain unverified.

Run [46581871868](https://github.com/mehrnet/t4panel/actions/runs/46581871868)
passed for candidate `749037a804cccc06e46ee8008f50c2755f0c21bf`. It covers
legacy timer/service state checks, safe lock modes, scheduler control
serialization, roster rollback on missing acknowledgment, the installed unit,
and the existing router, PHP-FPM and database rehearsals. The downloaded agent
archive SHA-256 is
`f554315fb9774078cf3e370bba6124568d7820cb02c4b58b7aba46ca0b8850f7`;
all downloaded artifact manifests verified. Legacy state checks use fixtures;
they do not prove an actual timer handoff or prevent an administrator from
starting the old timer after the check.

Run [46584238046](https://github.com/mehrnet/t4panel/actions/runs/46584238046)
passed for `452097a7e16cab176bfa1c56fb06b8e0647c32a8`. It exercised disposable
systemd legacy timer/service states, revision-aware roster updates and the
installed scheduler's disable/re-enable cycle. The downloaded agent archive's
SHA-256 is `332dad0908564df662243d9a373dab3107d33b36b30eac02c41eae3c6484379a`;
all downloaded artifact manifests verified. The test did not hand off a
running legacy cron or contact live bots.

Run [46588170647](https://github.com/mehrnet/t4panel/actions/runs/46588170647)
passed for candidate `e1fa36c660c0a96e376414cf13dd385749bfca9b`. On a disposable
systemd host it ran the actual legacy unit and runner with a fake PHP process,
waited for an active cron to drain, restarted the shared scheduler while both
runners were fenced, checked that the legacy runner could not start again,
completed the handoff, and rolled back after a held-lock interruption. The peer
bot remained in the roster. All four downloaded artifact checksums verified;
the agent archive SHA-256 is
`fc828d7206947509eaa5c7de606a4882302d4aa1ed13484b485ea1ca58c5707e`.
This did not reboot the host, execute bot code, contact Telegram, or deploy on
Pizza.

Run [46590521415](https://github.com/mehrnet/t4panel/actions/runs/46590521415)
passed for candidate `aed1ca82e8d15dfd82ed6fa6cb4d34d41aeb2330`. The shared
runner required an explicit owner, and the real legacy service exited cleanly
when started after shared ownership had made its PHP lock root-only. Handoff,
rollback, peer roster preservation, scheduler restart, and MariaDB checks
passed in isolated CI. All four downloaded artifact manifests verified; the
agent archive SHA-256 is
`8208f3f0589ede01f3787d11bdfdfc63d35ecd76605c273205cb681de7f52e08`.
No live bot was used; host reboot, real cron behavior, capacity and production
rollout remain unverified.

## Remaining rollout gates

- Rehearse an actual host reboot and interruption recovery during every
  handoff stage, then verify the exact deployed unit files, bot identity and
  recovery path before trying the pilot on Pizza. The real-unit handoff and
  rollback rehearsal passed isolated CI run 46588170647.
- Connect bot provisioning and lifecycle reconciliation to a root-owned roster
  updater with atomic edits and safe scheduler reload. Do not edit the roster
  from an owner-controlled request directly.
- Verify a bot's active PHP-FPM pool, selected CLI version, bootstrap, local
  Telegram API routing, worktree permissions, drain marker, and lock before
  enabling its cron entry.
- Load test representative tenant counts and cron workloads on isolated
  infrastructure. Establish acceptable coalescing and latency limits before
  using the scheduler for production jobs.
- Bound roster churn against surviving runners and unresolved reservations from
  earlier rosters. A roster's own capacity limit does not bound the combined
  set accumulated across successive roster changes.
- Keep both approved bots on their current owner until each full cutover is
  explicitly rehearsed. No live service was changed by this implementation.
