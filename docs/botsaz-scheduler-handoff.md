# Botsaz scheduler handoff: required contract

This describes the cooperation needed to move a bot while the Botsaz scheduler
remains available to other bots. An uninstalled, opt-in Botsaz dispatch-fence
candidate exists in [draft PR 1](https://github.com/mehrnet/botsaz-zone/pull/1).
It does not establish a safe handoff. The current t4panel guard still refuses to
dispatch when the known Botsaz scheduler unit exists, even when it is inactive.

Candidate `d80efff66d9967c046f1886a16119c10a399f9f3` passed Botsaz
[CI run 47580882808](https://github.com/mehrnet/botsaz-zone/actions/runs/47580882808),
including root-owned policy, an unprivileged dispatcher, a synthetic FastCGI
socket, manual and automatic dispatch, lock contention, restart, a killed
dispatcher and peer isolation. It persists uncertainty before dispatch and
never reports execution as drained. It preserves sealed, bot-scoped settings
across regeneration and prepares them only when known units are absent. It is
not installed, cannot clear uncertainty, and has not run real bot code or
Telegram. A loaded snapshot now rejects a changed settings seal and the settings
reader supports its 2,048-bot roster. Live activation and process-generation
acknowledgment are not wired; the seal check is not a process acknowledgment.

An opt-in process observation candidate is also present in draft PR 1. Botsaz
[CI run 47582343425](https://github.com/mehrnet/botsaz-zone/actions/runs/47582343425)
passed for `1c0ff2c2ada40f1ed6ba01f583203fbecef62850`, including a separate
synthetic scheduler process, challenge verification, peer PID, executable
digest, startup-seal changes and missing-seal rejection. The endpoint reports
`executionDrained: unknown`. Independently obtaining and revalidating actual
production service identities remains a coordinator requirement.
This observation does not acknowledge a bot transition or prove drain.

Botsaz [CI run 47582860596](https://github.com/mehrnet/botsaz-zone/actions/runs/47582860596)
passed for `a1c72ec9f1e0170bef9c27dd9d4f89da7cd67909`. A disposable systemd
runner started distinct synthetic scheduler, control and agent services using
the CI-built binary, checked their current active MainPID and executable digest,
and challenged each socket. Scheduler and control restarts rejected their old
PIDs; all three rejected a mismatched seal. The agent was held during its
initial local catalog request and killed before reconciliation. These synthetic
units are not the deployed Pizza units, and the test does not establish a bot
transition acknowledgment or drain.

A root-only observation coordinator candidate passed
[Botsaz CI run 47583586671](https://github.com/mehrnet/botsaz-zone/actions/runs/47583586671)
for `51d68e521b5efd4bef38bb81bdbcd276d302ca22`. It holds the selected bot's
dispatch lock, checks its transition generation, independently inspects each
systemd invocation, MainPID, process start time and pinned executable before
and after three fresh socket challenges. The disposable rehearsal rejects an
incorrect bot generation, executable digest and busy bot lock. This is a
point-in-time observation: the result deliberately says transition acknowledgment
is false and execution drain is unknown. It has not been installed or tested
against live service identities or real package code.

A later bot-scoped observation candidate passed
[Botsaz CI run 47583947368](https://github.com/mehrnet/botsaz-zone/actions/runs/47583947368)
for `4898a5d07cdc46b02571425c068972fd1cbfd2e1`. Each of the three known
processes reads the target bot's transition record, generation and lock identity
in its response to a root peer. The coordinator holds the bot lock during the
challenges and rechecks the record before returning. The result reports that
the services observed the transition, but keeps `transitionAcknowledged: false`
and `executionDrained: unknown`: it does not cover alternate launchers,
already-dispatched PHP workers or detached children. This candidate is not
installed and is not a cutover authorization.

A real, disposable PHP-FPM rehearsal passed in
[Botsaz CI run 47615037108](https://github.com/mehrnet/botsaz-zone/actions/runs/47615037108)
for `95539f3163eafbfd7f9382a75f03c416f5d93f29`. After client disconnect,
a synthetic job continued executing with the committed cron pool's disabled
PHP functions; a competing request was rejected by the actual cron bootstrap's
lock (with its production include replaced by an isolated fixture). A separate
fixture allowing process creation demonstrated a child surviving FastCGI
completion. The disabled-functions pool did not demonstrate detached process
creation. The candidate also interrupts a blocked FastCGI read on cancellation.
None of these observations proves that the deployed worker or its descendants
have drained. The candidate remains uninstalled, and the guard remains in place.

In [Botsaz CI run 47615336640](https://github.com/mehrnet/botsaz-zone/actions/runs/47615336640)
for `15b163fa881c983adaf578c04a75ee0cc56b7ab3`, an isolated rehearsal used the
actual bootstrap and a pool where process creation was enabled. The bootstrap
lock was still unavailable after
the PHP response while a detached child was outstanding, and became available
after that child finished. This is an observation of that fixture, not a
guarantee that all children inherit or retain the lock. The production-style
disabled-functions fixture remains separate, and neither fixture establishes a
boundary for historical work in the existing shared pool.

[Botsaz CI run 47643014575](https://github.com/mehrnet/botsaz-zone/actions/runs/47643014575)
passed for `95e33233a6f66b961caab8018e7ebc84897d7e1d`. On a disposable
delegated cgroup-v2 service, separate real PHP-FPM masters started in separate
bot subgroups before creating workers. A disconnected worker remained visible
after its master was killed; killing that subgroup left the peer responsive.
An old-pool worker remained outside the new subgroups even when they were empty.
In a separate restart fixture, a replacement supervisor observed surviving FPM
processes and drained the target subgroup without stopping the peer. These are
synthetic service fixtures: no privileged production supervisor or socket
handoff is implemented, and the old shared pool still has no verified recovery
boundary. Neither the fence nor uncertainty is cleared by this rehearsal.

An opt-in root-only shared FPM supervisor is now in the same draft. It can
prepare a private config from one generated legacy cron pool, start its FPM
master directly in a bot cgroup while holding the generation fence, and persist
launch and boot-bound cgroup identities. It can observe a response, inspect a
boundary, reset a verified empty boundary while Botsaz owns the bot, or explicitly
terminate that boundary during a matching transition. None of those operations
clears the historical uncertainty marker or authorizes a handoff. The isolated
[Botsaz CI run 47646002504](https://github.com/mehrnet/botsaz-zone/actions/runs/47646002504)
passed for `6e2ac910951e225996ed506b5731dd3611d5e913`, including real PHP-FPM,
fence and peer checks, supervisor restart, identity and boot mismatch rejection,
transition-only termination, prepared-config checks, and service-unit verify.
It also exercised the legacy marker and execution lock in a shared-FPM fixture.
That revision remained uninstalled and did not connect scheduler socket routing;
activation and verified recovery for old shared-pool work were also missing.

The later [isolated cron route draft](https://github.com/mehrnet/botsaz-zone/pull/2)
adds an opt-in route for the two designated test bots. The dispatcher retains
its generation fence and passes its descriptor to a root supervisor, which
checks the current policy and the FPM process, cgroup and prepared pool before
returning a connected descriptor. The client sends FastCGI only after those
checks; a missing or rejected route does not use the shared socket. Unenrolled
bots retain their existing route. The scheduler identity remains trusted to hold
the fence throughout the request, and received descriptors are atomically
close-on-exec.

[Full Botsaz CI run 47814963535](https://github.com/mehrnet/botsaz-zone/actions/runs/47814963535)
passed for draft head `6b5cd2a50d6db67e0b60370902b4186b95aaaa7c`, including
restricted systemd services, automatic and manual cron, pinned Mirzabot and
Faoxima entrypoints, malformed and untrusted requests, stale generations,
replaced sockets, disconnect, restart and a responsive peer. The downloaded
experimental archive passed its SHA-256 check:
`179153ab3bad08ca01b9da0907714247c36daaaba0b973ea116ba09b99636689`.
Its CI checkout `0d635a623fc97b8a518a38b98f13093b5d968b0e` has the same tree
as that draft head. The route is not installed. PHP work surviving disconnect
remains uncertain; the new cron boundary does not include historical shared-pool
work, webhook/public traffic or every local Bot API caller. It cannot authorize
a live cutover or establish a consistent backup.

[Botsaz CI run 47647366837](https://github.com/mehrnet/botsaz-zone/actions/runs/47647366837)
passed for `4927ec23019134cc129dfc3dcee2b3e870bba0a2`. It combined the
candidate supervisor with all three synthetic dispatch services and checked
the target transition, peer response and preservation of historical
uncertainty. Its isolated, network-separated FPM fixtures also entered pinned
Mirzabot `6c0944b2cad444bc7c83e7882c012cc7ef75a070` and Faoxima
`a96ccf23a6693bf52313e1f0f78ea000ef702111` cron entrypoints. They used
synthetic tenant files and no customer database; they do not prove complete
package functionality or Telegram delivery. The supervisor now requires an
explicit PHP-FPM binary and digest, prepares private configs, probes the new
socket and rejects stale configs. A source comparison is not an atomic routing
or old-drain proof.

[Botsaz CI run 47647868205](https://github.com/mehrnet/botsaz-zone/actions/runs/47647868205)
passed for `c51af6c75f897f040b941f1b16ddbc1fb0aed069`, including fenced
rollback to a new Botsaz generation, target-only termination and peer isolation.
The downloaded experimental artifact passed its SHA-256 check:
`d9376873d3ac5ec5b698cc29c178def4361af7db24d87de4394062dfdaccf3a9`.
Its recorded CI checkout was merge commit `2221fe179dbc101e26145e11bc8eee62d279fcbf`,
whose second parent is the candidate commit above. The tested binary was
byte-compared with the one in the archive. This is not a deployment artifact
for live cutover until the remaining coordination and recovery work is complete.

[Botsaz CI run 47648897594](https://github.com/mehrnet/botsaz-zone/actions/runs/47648897594)
passed for candidate `7dd0fdf`. Selected bot lifecycle, restore, deploy,
delete, rebuild, migration, backup, import/export and webhook registration
operations use the per-bot lease. A synthetic local Bot API test checked that
the target is fenced while a peer can still be reconciled. This candidate is
not installed. [Botsaz CI run 47649073313](https://github.com/mehrnet/botsaz-zone/actions/runs/47649073313)
passed for `7c517ff`, adding fenced ingress and replay, retained pending
files on a fenced ingress, retryable responses and refreshed webhook state.
The legacy inbox still needs a crash-safe transfer protocol.
The subsequent [CI run 47649176795](https://github.com/mehrnet/botsaz-zone/actions/runs/47649176795)
passed for `fe22f77`, including rechecking that refreshed webhook state still
belongs to the same bot and deployment, and rejecting replay during restore.

The current fence command accepts a caller-selected generation and does not
remember every previously used generation. Reusing an old value could make a
stale observation appear current. An uninstalled candidate reserves
generations in the root-owned policy directory before publication, rejects
reuse and fences dispatch when the current reservation is missing.
[Botsaz CI run 47649236020](https://github.com/mehrnet/botsaz-zone/actions/runs/47649236020)
passed for `b0cfc27`, including interrupted reservation and reuse tests. It
still needs a recovery plan for older or restored policy directories before
treating observations as acknowledgments.

[Botsaz CI run 47649422004](https://github.com/mehrnet/botsaz-zone/actions/runs/47649422004)
passed for draft head `48770a968ab1a6eb2ea9060c26cabe25341dbc79`, including
the reservation checks and webhook state lookup by bot ID. The downloaded
experimental archive passed its SHA-256 check:
`93779ee6f7b43996d99e884df5541b515490f56cbbe675f3ea94335207258227`.
Its recorded CI checkout `76064dc41fece3b6d27bfc6bf06c8be108407633` is the
merge commit with that draft head as its second parent. This candidate is not
installed and is not sufficient to authorize a live cutover.

[Botsaz CI run 47649712049](https://github.com/mehrnet/botsaz-zone/actions/runs/47649712049)
passed for draft head `74577fc6bf211dd4007903d9439ac3cd5b6b8ef0`. Its
coordinated webhook dispatch records the existing durable uncertainty marker
before FastCGI execution. The marker is not cleared on a response or timeout;
it is not a proof that a historical worker or child has stopped.

[Botsaz CI run 47706085077](https://github.com/mehrnet/botsaz-zone/actions/runs/47706085077)
passed for draft head `f26ba40ccd2f491689f82ceaefd33a1e9940b12e`. The
uninstalled ingress takes the bot fence before changing its local spool and
returns a retryable error for new deliveries during transition. A root-only
test-bot capture copies bounded numeric pending and completion files under that
fence, double-checks source state and writes private, marked output. Its
synthetic digest is checked by the t4panel importer fixture. The result still
reports `sourceComplete: false` and `executionDrained: unknown`; upstream retry
retention, other writers and live service activation are not established.

The newer [Botsaz CI run 47709361915](https://github.com/mehrnet/botsaz-zone/actions/runs/47709361915)
passed for draft head `914ca8edb9f38767cef507d0f98e744aa5de744f`. Its root-only
capture requires a protected shared key and authenticates the receipt without
asserting completeness or drain. The exact CI-built capture was also imported
into the fenced t4panel candidate `d249e4d8bff8483d56d60c0b90e8ca96adcfad9c`
in [cross-runtime run 47709361950](https://github.com/mehrnet/botsaz-zone/actions/runs/47709361950).
That synthetic rehearsal covered a wrong key, idempotent retry and an
unaffected peer. The downloaded source archive passed its SHA-256 check:
`553a08c630357daa60dbdb993340d464f23dfd386aef79b0f161137b29a514c6`.
Its recorded CI checkout `dbdac93b0a0294d038af387ba227ebbfde768e77` has that
draft head as its second parent. The candidate remains uninstalled.

The newer [cross-runtime run 47711578980](https://github.com/mehrnet/botsaz-zone/actions/runs/47711578980)
used the actual CI-built Botsaz capture at `d036570` and t4panel `3d6871d`.
It also staged synthetic closed Telegram state over pinned mTLS, preserved
opaque hashed and noncanonical numeric completion markers, and imported the
inbox under the same target fence. Both synthetic runtimes remained stopped.
The matching [full source run 47711578969](https://github.com/mehrnet/botsaz-zone/actions/runs/47711578969)
passed; the downloaded archive checksum is
`3e24521ed20e73629b26891740ddd3894e17d5f152be6ab00f0e5a3e7988db95`.
Its recorded CI checkout `73518bb9460b02b6f29575e75fe4d5c08e266d4b` has the
tested draft as its second parent. This rehearsal did not contact Telegram or
establish that live source writers and workers have stopped.

The latest [cross-runtime run 47712302028](https://github.com/mehrnet/botsaz-zone/actions/runs/47712302028)
additionally verifies that the authenticated capture cannot be reused with a
different ownership epoch. Its source draft `27efb3e` passed
[full CI run 47712301978](https://github.com/mehrnet/botsaz-zone/actions/runs/47712301978);
the downloaded archive checksum is
`4b09d6d58bf0ecb157378358aa9af3bfbdfeb139bf970e47982b8b47fd5358ea`.
CI checkout `1324c5734a1c0bd323fe751c9236a0f78c3a1e22` has that draft as its
second parent. The target `8c50e1f` passed
[full t4panel CI run 47712159050](https://github.com/mehrnet/t4panel/actions/runs/47712159050).

A read-only Pizza check on 2026-12-06 found the Botsaz scheduler and shared
FPM active, the shared t4panel scheduler absent, `8973044179` in the generated
Botsaz scheduler roster, and `8863203143` on its t4panel cron timer. The
installed PHP bootstrap and cron-bootstrap hashes matched the draft templates.
The running shared FPM binary and `/usr/sbin/php-fpm8.2` also had the same
SHA-256 `c1be2b8b27e4d4b49959a6b714d2adaf6e4022cfe2312872e5e1cd5cb69fccb8`;
this is a point-in-time observation and must be rechecked before any use.
The generated cron pools for the two bots specify a 60-second FPM termination
setting and disable process-launch functions; this does not prove which config
was loaded or that workers and descendants have drained. Other live bots were
not modified.

For `8973044179`, a further read-only inspection found its legacy instance
directory owned by `www-data` and mode 0755, and both its execution and cron
lock files owned by `www-data` and mode 0660. The installed bootstrap uses
those tenant-directory locks. A process with that identity can replace a lock
or marker through the writable directory, so an exclusive lock on its own
cannot serve as a tamper-resistant handoff proof. This observation is specific
to that bot and point in time; it does not inspect or change other tenants.

## Required behavior

- A root-controlled, bot-scoped ownership record must have a durable generation
  and an explicit `botsaz`, `transition`, or `t4panel` owner. Unknown, malformed,
  stale, or unavailable state must fence both dispatchers. A generation prevents
  a delayed acknowledgment from satisfying a later handoff.
- Both automatic Botsaz dispatch and its separate manual-run path must check the
  same record under the same bot-scoped dispatch lock immediately before each
  FastCGI request. Acquiring the lock, rechecking ownership, recording execution
  intent, and dispatching must be serialized against starting a transition.
  Checking the marker during an earlier scan is insufficient.
- The transition first fences new work, then obtains an acknowledgment from the
  specific running Botsaz scheduler generation and from every other dispatch
  path. A config reload, elapsed timer, missing roster entry, or inactive unit
  alone is not that acknowledgment. A scheduler restart must continue honoring
  the fence before it can dispatch any work.
- Execution intent and uncertain outcomes must survive crashes and reboot. A
  FastCGI timeout, disconnected client, lost scheduler process, or missing
  response cannot establish that the PHP worker or detached descendants ended.
  The bot remains fenced until a verified execution boundary is empty or an
  explicitly documented recovery procedure resolves the uncertainty. Successful
  FastCGI completion alone does not establish that detached children ended.
- Only after the old dispatchers acknowledge the exact generation and the old
  work boundary is proven empty may t4panel grant itself ownership and enable
  the bot. Rollback uses the same fence and drain in reverse; it must never
  enable both owners. Journal every transition before the related side effect so
  interrupted operations can resume conservatively.
- A peer bot must continue running throughout a bot-scoped handoff. No shared
  service restart, production bot failure injection, or assumptions about
  another tenant's process are allowed for a live test.

## Protected webhook journal and combined capture

The uninstalled [webhook routing draft](https://github.com/mehrnet/botsaz-zone/pull/3)
and [journal draft](https://github.com/mehrnet/botsaz-zone/pull/4) route the
selected bot's webhook through its verified FPM pool and a root-owned spool.
The journal orders admitted updates, holds later updates after an uncertain
result and starts unreviewed until an explicit fresh-offline-zone activation.
Status is bot- and generation-scoped and does not return payloads. Full
[Botsaz CI run 47831746462](https://github.com/mehrnet/botsaz-zone/actions/runs/47831746462)
passed for `03dfb17`; its downloaded package verified as
`5919da5a691bf946ea2501ea8a433d7ea4aa58a5f31f7a727779d9e5e8fe6b14`.

The [combined-capture draft](https://github.com/mehrnet/botsaz-zone/pull/5)
copies the protected and historical pending/done files into a single
authenticated snapshot, refusing conflicts, missing records and changed
sources. Full [run 47834808044](https://github.com/mehrnet/botsaz-zone/actions/runs/47834808044)
and [cross-runtime run 47834808050](https://github.com/mehrnet/botsaz-zone/actions/runs/47834808050)
passed for `b9ee72d`; the package checksum is
`978b0d2fc16cf85f492eaa25800c0fcf109eaab88f660bfb00e6ec745c892153`.
That capture leaves the source journal intact. The separate
[portable-journal draft](https://github.com/mehrnet/botsaz-zone/pull/6) copies
and verifies the journal with an authenticated proof binding it to the inbox
snapshot. Full [run 47838437787](https://github.com/mehrnet/botsaz-zone/actions/runs/47838437787)
and [cross-runtime run 47838437851](https://github.com/mehrnet/botsaz-zone/actions/runs/47838437851)
passed for `4434199`; the package checksum is
`6e86848c2afb1a76f98bae95180640477888504ec3013f4f072774c58deb4da4`.
The [offline journal restore draft](https://github.com/mehrnet/botsaz-zone/pull/7)
installs a verified pair into a fresh zone while holding the selected bot
stopped. It preserves the previous and interrupted directories and reports
their presence without authorizing activation. Its hold is enforced at the
candidate scheduler, manual path and isolated FPM broker; older binaries do
not understand it. Full [run 47842309571](https://github.com/mehrnet/botsaz-zone/actions/runs/47842309571)
and [cross-runtime run 47842309213](https://github.com/mehrnet/botsaz-zone/actions/runs/47842309213)
passed for `e64e457`; its package checksum is
`16a03c23353f04969771bfb0c7cf3cc6f149c205536135b8840ffcdf453323d1`.
The real FPM fixture observed PHP continuing after a successful response, so a
completed response does not establish execution drain. This restore remains
uninstalled and cannot release its hold or establish Telegram ownership.
The 100,000-record journal bound, uncertain-result resolution, historical
dispatcher and PHP drain, direct writers, Telegram ownership and source
completeness remain open. No candidate was installed on a live zone.

## Verification still needed

The existing Botsaz FastCGI workers are not children of the t4panel scheduler's
cgroups. Before defining a drain acknowledgment, verify the exact deployed
Botsaz worker identity, pool configuration, timeout behavior, detached process
behavior, and manual dispatch paths for the designated test bot. Rehearse the
real package and exact candidate on an isolated host, including scheduler and
control-service restart, FastCGI timeout, detached child, stale acknowledgment,
lock contention, rollback, and an unaffected peer. Keep Telegram and customer
data out of fixtures. The existing synthetic t4panel cgroup test does not prove
any of these Botsaz-side properties.
