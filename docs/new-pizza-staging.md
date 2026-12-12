# New Pizza staging zone

On 2026-12-09, `150.40.127.15` was prepared as a separate t4panel-only
zone. On 2026-12-10, the authorized test bots `8863203143` and `8973044179`
were cold-migrated to it. The original Pizza domains and other Botsaz deployments remain in
place. These test migrations do not establish production parity or
authorize migration of customer bots.

The host is a Debian 13 KVM VM with four vCPUs, 3.8 GiB RAM and a 50 GB disk.
It has an 8 GiB swap file in addition to its original 512 MiB swap partition;
both were active after a reboot. There were about 33 GiB free after setup.
Swap is disk-backed and does not replace physical memory. The host clock was
initially one hour fast; it was corrected, set to UTC and synchronized with
`systemd-timesyncd`. Sustained workload capacity remains unverified.
The guest reports `vda` as rotational, which does not establish the provider's
physical storage type. On the otherwise empty VM, a short queue-depth-one
probe against disposable 64 MiB files issued 1,024 direct 4 KiB reads and
1,024 direct 4 KiB writes: approximately 3,073 read IOPS (0.596 ms p95) and
2,105 write IOPS including a final fsync (0.916 ms p95). These are momentary
guest-side measurements, not sustained swap or concurrent workload results;
the provider's caching behavior is unknown. The probe files were deleted.

A read-only check on 2026-12-11 found both swap devices active and unused,
roughly 32 GiB free on the root filesystem and no failed systemd units. The
only non-loopback listeners were SSH on port 22 and HTTPS on port 443 (TCP and
UDP). This is a point-in-time observation, not a capacity or firewall audit.

## Installed staging services

The original installed agent and router used the checksum-verified artifacts for
`02816b3e34075485f876b3dda151ee52caba0750` from successful
[CI run 48324413864](https://github.com/mehrnet/t4panel/actions/runs/48324413864).
The agent was subsequently upgraded to `e330a872ea2a3ca2c36999f8d904624d72493ced`
from successful [CI run 48534581487](https://github.com/mehrnet/t4panel/actions/runs/48534581487).
The shared PHP runtime fixes were installed from checksum-verified focused
[CI run 48539332167](https://github.com/mehrnet/t4panel/actions/runs/48539332167),
revision `43400865638a715b6088befd64dfcef558d87d1d`.
The previous agent release and both artifact sets remain under
`/opt/t4panel-agent/releases` and `/root/t4panel-artifacts` respectively.
The scheduler ownership guard and Telegram service unit also match the
checksum-verified runtime archive for `6727f5e467998a1dc65cf1312f3303a12613fa03`
from successful [CI run 48332836569](https://github.com/mehrnet/t4panel/actions/runs/48332836569).
The guard has executable mode 0755; the agent binary was not upgraded by this
helper verification.

The local Telegram compatibility bridge is installed from the checksum-verified
artifact for `2497c3c3276c3f0b80c14be83ed1dca828901555`, built and tested in
[CI run 48376360133](https://github.com/mehrnet/t4panel/actions/runs/48376360133).
It is a shared service at `127.0.0.1:48082`. A name-constrained local CA and
Caddy site serve the original `api.telegram.org` hostname on loopback; the
dedicated host's `/etc/hosts` resolves that name locally. A daily timer checks
the certificate. Caddy's runtime logger redacts request URIs. An external
connection to the Telegram proxy was denied, an upstream failure returned 502
without the synthetic token appearing in Caddy's journal, and a synthetic
local media download succeeded while a different bot token was denied.
See [local Telegram bridge](local-telegram-bridge.md).

- The agent listens on `127.0.0.1:7310`. Dynamic worktrees, private staging,
  a database registry and sealed mutation fences are configured. Its
  writable filesystem scope was reviewed on this empty host before enabling
  the `CAP_CHOWN` drop-in needed to preserve file ownership. The capability
  applies to the agent's full writable scope; re-audit it if that scope changes.
- The dedicated Nginx router listens on `127.0.0.1:18443` with a
  deny-by-default inventory and both test-bot routes enabled. The agent's
  router policy watcher and test-bot lifecycle socket are active.
- The shared scheduler has two enabled test-bot entries and a sealed journal.
  The bots use shared PHP 8.5 and 8.2 masters with dedicated runtime identities.
- The update receiver/dispatcher is running for both test bots. Their local
  Telegram webhooks are registered with the durable receiver.
- MariaDB is local. PHP 7.4 and 8.1 through 8.6 are installed from the Sury
  repository, with 8.2 as the CLI default. The existing runtime expects
  `/opt/t4panel/php/<version>` for versions other than 8.2; root-owned links
  point those paths at the installed system binaries and CLI configuration.
  These links are a staging compatibility layout. The first test bot's selector was
  exercised through a real 8.5 → 8.4 → 8.5 switch while the bot was drained.
- The local Telegram Bot API runs at `127.0.0.1:48081` in local mode using
  the digest-pinned image in `deploy/t4panel-telegram-api.service`. Its root-only
  environment file holds Telegram application credentials. The closed test
  bots' state was transferred during the cutovers. The data parent is private;
  the local compatibility bridge mediates per-bot file access.

Caddy listens on public port 443. The separate staging hostname
`t4panel-pizza-next.mehrnet.com` is a new proxied record and uses a Cloudflare
Origin CA certificate, expiring on 2027-12-09. A configuration rule applies
strict origin validation to that hostname only; the existing zone-wide SSL
mode and other hostnames were not changed. Its Caddy admin API is a Unix
socket in a mode-0700 directory, and Caddy cannot read `/t4panel`. The IP
site uses an internally issued staging certificate. The production login
Worker retains the existing `ZONE_ROUTES` secret and uses a separate
`EXTRA_ZONE_ROUTES` secret for the new zone.
Unused Avahi discovery and its socket were disabled on the dedicated host;
the agent, database, router and local Bot API listen on loopback.

## Observed checks

- All seven installed PHP versions served a synthetic FastCGI request with
  the expected `mysqli`, `curl` and OPcache extensions.
- Public staging HTTPS, CORS preflight, a locally generated test-session
  exchange, missing-workspace behavior, unauthorized access and cross-bot
  denial passed. With a deliberately untrusted staging-origin certificate,
  Cloudflare returned HTTP 526; the valid origin certificate was restored and
  the health endpoint returned HTTP 200.
- A temporary staging-only ingress route sent a browser-like HTTPS request
  through Cloudflare, Caddy, the router and a synthetic tenant's PHP 8.5 FPM
  pool. The script response succeeded and a request for its private config
  returned 404. The route and synthetic tenant were removed afterward. A
  Python urllib user agent received Cloudflare error 1010; non-browser client
  access and applicable Cloudflare security rules must be verified before
  relying on this ingress for bot traffic.
- Two synthetic, disposable worktrees and MariaDB schemas passed file read,
  save, stale-write rejection, upload, copy, move, delete, scoped database
  reads and writes, and cross-bot denial. Ownership and mode were preserved
  on save, and a query attempting to read the peer schema was denied. Their
  trees, users, database accounts and schemas were removed. The registry and
  scheduler roster were empty afterwards.
- A separate synthetic tenant served a PHP 8.5 request through the shared
  FPM pool and loopback router. The shared scheduler ran its test cron using
  the same PHP version. Removing the synthetic PHP lock before scheduler
  retirement initially left a fail-closed reservation; after verifying the
  fixture had no surviving work, the lock was restored so the scheduler could
  retire its own record. A repeat rehearsal waited for retirement before
  cleanup and left the roster, journal and routes empty. Future teardown must
  likewise retain the lock until the scheduler has acknowledged retirement.
  The scheduler ownership guard also needed executable mode on this host;
  its repository mode and packaged-artifact check were corrected afterwards.
- With a fake token and secret, the candidate update service rejected an
  invalid secret, durably accepted a synthetic webhook, delivered it to the
  synthetic PHP tenant and suppressed a duplicate. The test service and its
  synthetic inbox were stopped and removed. No Telegram webhook was changed
  and no Telegram message was sent.
- The host was rebooted. Swap, the agent, router, lifecycle socket, scheduler,
  MariaDB, Caddy and local Telegram service returned active. The synthetic
  file/database checks passed again after reboot. These observations do not
  prove real bot delivery or production-scale behavior.

## Test-bot preseed

On 2026-12-09, a read-only copy of approved test bot `8863203143` was sent
over SSH from the original Pizza host to the root-only directory
`/var/lib/t4panel-preseed/8863203143-20261209`. It contains credentials and
bot data; the directory is mode 0700 and the archives are mode 0600. The
archive checksums were verified. A private preview restored the Git working
tree at revision `6c0944b2cad4`, including its 13 modified or untracked
entries. A SQL snapshot restored 29 InnoDB tables into a separate preview
schema through a schema-scoped Unix-socket account; that account was denied
access to MariaDB's system credentials.

The original bot remained active during these initial copies. Files and SQL were
captured at different times, the preview does not apply the original ACLs,
and neither Telegram state nor pending updates were transferred. This is a
preseed for isolated testing, not a consistent recovery point or an
authorized activation. A separate drained capture was taken for the cutover
described below.

A separate standby copy was prepared under `/t4panel/8863203143`, owned by its
dedicated runtime user. Its target database has separate scoped PHP and panel
accounts, and its configuration points to the new database and test hostname.
The agent read the standby files and listed all 29 tables through the staged
HTTPS endpoint with a test session. It remained fenced until the live handoff.

The new proxied hostname `8863203143.mehrnet.com` is routed to this server
with host-scoped strict origin TLS, while the original domains remain unchanged.
It returned HTTP 421 while the public route was fenced and is now the test
bot's new public hostname.

The separate [workspace preview](https://t4panel-preview.mehrnet.com) uses
`t4panel-api-preview.mehrnet.com`. It initially used the isolated D1 database
`t4panel-test-preview`; after cutover, the preview login was restricted to
`8863203143` and bound to the current central credential database. The copied
password digest was removed from the preview database so it cannot become a
stale alternate credential. The zone proxy rejects workspace mutations from
the preview origin. The preview build displays a read-only notice and comes
from checksum-verified [CI run 48525638791](https://github.com/mehrnet/t4panel/actions/runs/48525638791).
End-to-end tests exercised current-credential sign-in, session exchange,
files and tables, peer denial and write rejection. Temporary test credentials
were removed, and the original test-bot password digest was restored.

The temporary cross-zone session bridge is installed and enabled for the test
bot with a time-limited mapping. Its checksum-verified artifact was built by
[CI run 48386441471](https://github.com/mehrnet/t4panel/actions/runs/48386441471).
An isolated mapping with synthetic source credentials verified session
translation, refresh and peer denial before the real mapping was installed.
The old, test-only panel proxy now relays existing sessions to the new zone;
the old panel agent remains stopped.

An independent copy of the real bot and database was run under an isolated
network namespace with a fake Telegram server. A synthetic `/start` was
delivered through PHP 8.5 using the bot's existing query-secret convention;
its `sendMessage` calls reached only the fake server. The real cron dispatcher
then ran with PHP 8.5 and PDO MySQL: ten jobs due during that rehearsal
reported no errors. No real Telegram message was sent. This does not establish
live delivery, complete package compatibility, or safe source ownership
transfer.

A shared boot restoration service from the checksum-verified artifact for
`05426964b39b41f245c050d1f416db06796c0e00` was installed after focused
[CI run 48382518658](https://github.com/mehrnet/t4panel/actions/runs/48382518658).
After rebooting the new host, it recreated the test bot's runtime and stopped
fence before the shared PHP, update and scheduler services started. PHP
returned 503 for the stopped bot, the public route remained closed, the
scheduler roster stayed empty, and the Telegram bridge and swap came back.

## Test-bot cutover

On 2026-12-10, the old test-only timer, webhook listener, PHP worker and panel
agent were stopped after a drain marker was set. The test schema's tables were
held under a read lock during capture and handoff. A fresh archive includes
the Git tree, SQL, legacy inbox and closed local Telegram state; its checksums
were verified on the target, and all 29 restored table counts matched. The
source backup is under `/var/lib/t4panel-cutover/8863203143` on old Pizza and
the target copy is under `/var/lib/t4panel-cutover-incoming/8863203143`.
Both locations contain private bot data and are root-only.

The old local webhook was removed with `drop_pending_updates=false`, then the
local bot instance was closed. A bot-specific immutable directory prevents the
old shared Bot API from reopening the transferred state. The same image was
rehearsed separately: a request for a fenced synthetic bot failed without
stopping the server or blocking another synthetic bot. The new local API
confirmed the test bot identity and its new webhook, with zero pending updates
at the time of inspection. No synthetic message was sent to real Telegram.

The new lifecycle and public route are running; the shared scheduler is
enabled and has completed real runs under PHP 8.5 with no reported job errors.
The production login placement now points only this bot to `pizza-next`.
Fresh logins and a session issued before the move both accessed the target;
file upload, editing, deletion, cross-bot denial and private public-path
blocking were checked. A disposable table also passed database querying,
inline editing, stale-write rejection and a confirmed SQL write, and was then
removed. The scoped Git-history socket was installed from the verified runtime
artifact and history was checked through both new and pre-migration sessions.
The pre-migration snapshot is not a current rollback
after the target has accepted writes: reverse migration must first capture
the new authoritative data and Telegram state while draining the target.

On 2026-12-10, the update inbox for `8863203143` held eleven verified
completion receipts and zero queued updates. The check did not inspect message
contents or verify what the user saw. The owner runtime view reported reachable
PHP, a matching local webhook and an active scheduler, with 88 successful and
zero failed scheduler runs at one observation. The managed PHP error log was
readable by the agent while its access log remained private.

The second authorized test bot, `8973044179`, was initially copied from the original Botsaz
zone. A point-in-time copy of its Faoxima 1.2.0 files and InnoDB database was
placed in root-only preseed directories on both hosts. That copy was taken while
the source was live and is not a cutover backup. A network-isolated rehearsal
used a separate MariaDB instance, synthetic bot credentials and a fake
Telegram server. With the compatibility bootstrap, `/start` reached the fake
server through the durable dispatcher, and the shared PHP 8.2 cron runner exited
successfully. No real Telegram messages were sent during that rehearsal.

Later on 2026-12-10, the second bot was cold-migrated to `pizza-next`.
The original deployment was marked stopped and its test-only drain marker,
legacy inbox and old local Telegram state were fenced without restarting the
shared Botsaz services. Its dedicated database account was locked and its
tables were held under a read lock during capture. The old webhook was removed
with `drop_pending_updates=false`, and the local bot was closed before its
state was transferred. A temporary operator connection closed while the read
lock was held; the test database account remained locked, the source fences
remained in place, and the read lock was reacquired before transfer. Checksums
and all source table counts still matched. The source read lock was released
only after target ownership was established; the source account remains locked.

The fresh capture resides in root-only `/var/lib/t4panel-cutover/8973044179`
on the original host and `/var/lib/t4panel-cutover-incoming/8973044179` on
the new zone. It includes the working tree, SQL, legacy inbox and closed local
Telegram state; both copies contain private bot data. All 72 restored table
counts matched. The new tree retains upstream Faoxima v1.2.0 Git history at
`a96ccf23a6693bf52313e1f0f78ea000ef702111`, with the captured package and
tenant files in the working tree. A prior standby and its database backup were
retained. The preseed and cutover capture are not valid rollback copies once
the target has accepted writes.

There were no pending legacy inbox files at capture. Ten older completion
markers did not contain payload hashes and were retained as unverified, not
asserted to be completed with known content. The new update-status socket
reports those markers and zero queued or uncertain updates at the observation.
The new local Telegram server confirmed the bot identity and the expected
webhook, with zero Telegram pending updates. Its PHP 8.2 scheduler was enabled;
115 runs had succeeded and none failed at a later observation. That counter
does not prove every package-level job completed its intended work. A static
file was served through the separate test hostname `8973044179.mehrnet.com`;
the package returned HTTP 403 at its root. Fresh owner login, file and database
listing, Git history, runtime status, update status, peer denial and a
temporary relay for pre-cutover sessions were checked. No real test message
was sent, and user-visible inbound delivery remains unobserved.

The scheduler now gives PHP CLI descendants an inherited managed bootstrap and
a `php` executable pinned to the bot's selected version. The exact focused
[CI run 48549338560](https://github.com/mehrnet/t4panel/actions/runs/48549338560)
and [full CI run 48549338609](https://github.com/mehrnet/t4panel/actions/runs/48549338609)
passed for `4f5bdbd`. The checksum-verified scheduler files were installed
without restarting the scheduler; the first test bot continued running and an
isolated Faoxima copy passed the fake-Telegram webhook and cron rehearsal.
A further private-network rehearsal configured a single synthetic broadcast
recipient in the copied bot, ran its actual scheduled broadcast job, observed
two sends to the fake Telegram service, and verified the synthetic queue was
removed. This did not send a real message or prove live recipient delivery.

The update receiver uses a protected, append-only test-bot roster. The second
bot was admitted without restarting the first bot's receiver. Focused
[CI run 48542943791](https://github.com/mehrnet/t4panel/actions/runs/48542943791)
covered roster admission and a wake-up race. The owner update-control socket
was installed from the checksum-verified runtime artifact in full
[CI run 48549338609](https://github.com/mehrnet/t4panel/actions/runs/48549338609);
the status and uncertain-update endpoints then returned HTTP 200 for the
second bot. Production-scale provisioning remains incomplete.

The second bot's isolated Faoxima copy also uploaded a synthetic document and
retrieved it through the local-file compatibility bridge against a fake
Telegram service. No real Telegram recipient was contacted in that rehearsal.

On 2026-12-11, both test bots' dedicated runtime identities called the
read-only `getMe` method through `https://api.telegram.org` using their
selected PHP CLI versions, 8.5 and 8.2 respectively. The hostname resolved
only to loopback, the TLS connection's peer was loopback, and the local Bot
API returned HTTP 200 and the expected bot ID for each request. No message
was sent. A temporary private PHP probe was also executed through each bot's
actual FastCGI pool and confirmed the expected identity and loopback peer;
the probes were removed afterward. This verifies the CLI and FPM compatibility
routes for that method; it does not establish a fresh external Telegram
response, execution of the bot's own webhook code, media delivery or a
user-visible bot reply.

On 2026-12-10, disposable public files in each test worktree were reachable
through the new zone's Caddy and Nginx route, while links into the peer tree or
outside the worktree and the checked Git and config paths returned 403 or 404.
All temporary fixtures were removed. This is a point-in-time check of the two
test routes, not a general proof for every application route or PHP library.

A later read-only public check on 2026-12-11 returned HTTP 200 for the first
test bot's `/app/` and for `/api` after its HTTP 301 redirect. The `.git/config`
path returned HTTP 404 on both test-bot domains. These checks do not establish
authenticated API behavior or general router safety.

The scheduler's PHP CLI preparation now publishes its configuration by atomic
rename and recovers recognized leftovers from an interrupted older hard-link
publication. [Focused CI run 48581247506](https://github.com/mehrnet/t4panel/actions/runs/48581247506)
passed process-interruption, unsafe-link, concurrent-creation and PHP
inheritance tests for `3f906ae`. Its checksum-verified CLI helper was installed
without restarting the scheduler; both test bots subsequently completed runs
with zero recorded failures. This counter does not prove a job's business result.

The new zone agent was upgraded to `8b7e32c930b14c2a62b4310b89757754cef894b7`
from the checksum-verified artifact in [CI run 48577423625](https://github.com/mehrnet/t4panel/actions/runs/48577423625).
Before the switch, a temporary sidecar exercised confirmed table operations,
database-scope denial and cross-bot denial. After the switch, both
test bots' file, database, runtime and update-status reads and peer denial
passed. A disposable second-bot workspace test through the public zone endpoint
exercised file creation, upload, save, stale-write conflict, copy, move and
delete, as well as confirmed table creation and SQL writes; its files and table
were removed. The shared scheduler, update receiver and router were not
restarted. Schema changes can commit partially on MariaDB errors and live
delivery for the second bot is still unobserved.

The second test bot's shared PHP selector was also exercised on the live new
zone: while it was stopped, its version changed 8.2 → 8.3 → 8.2, then it
resumed. The first test bot remained running. Both reported matching local
webhooks, zero pending updates, reachable PHP and active schedulers afterward;
this point-in-time check does not prove a user-visible reply.

The browser workspace from [focused CI run 48583093128](https://github.com/mehrnet/t4panel/actions/runs/48583093128)
was deployed as Worker version `6205bb05-8d13-4de0-b733-e5b2779152f8`.
Its 36 current and retained assets and the test-bot database SPA route were
verified. The browser can open the query editor for an empty database; confirmed
table and index changes use the new zone agent's schema support.

Both protected cutover snapshots were restored without touching the live bots
into disposable, network-disabled MariaDB instances on the new zone. The
first snapshot's Git revision, Git object integrity, private configuration,
recorded root/config ownership and mode, and all 29 recorded table counts
matched. The second snapshot's release and tenant-file overlay and all 72
recorded table counts matched. Its original capture did not contain Git
history. Each scratch restore was removed. These are historical cutover
snapshots; neither includes writes made after migration and neither is a
current rollback point.

New stopped-bot backup sets were subsequently captured from each running test
bot in turn using the checksum-verified `146a9f4` artifact from focused
[CI run 48639197510](https://github.com/mehrnet/t4panel/actions/runs/48639197510).
Each bot resumed, and the peer stayed running. Separate network-isolated scratch
restores verified the 29 and 72 base tables, `utf8mb4_unicode_ci` defaults and
Git object integrity for the current worktrees. Both restored inbox snapshots
contained zero queued or leased updates at capture. Each scratch instance was
removed. The authenticated sets and key are kept privately on the zone and in
a separate local copy; see [test-bot backups](test-bot-backups.md). The sets
omit Telegram local-server state, do not fence privileged external writers and
become stale once the bot resumes. They are not automatic rollback authority.

A later journaled cold backup of `8863203143` used the checksum-verified
`c4b87b7` artifact from [focused CI run 48641822033](https://github.com/mehrnet/t4panel/actions/runs/48641822033).
The bot resumed, the peer stayed running, and the new capture restored 29
tables with matching collation and valid Git history in a network-isolated
scratch database. The backup journal was empty after completion. An
already-running recovery record was also cleared without changing the bot's
state; process-kill recovery was exercised only in CI. The private set has
an independently checksum-verified off-zone copy.
After the backup, both inboxes reported zero queued, leased or uncertain
updates and idle workers. The second bot still retains the ten historical
unverified legacy receipts described above; this check does not verify their
delivery or any new user-visible reply.

The file manager uploaded and edited a disposable PHP file for each test bot;
the next request through Caddy, the router and the bot's PHP-FPM pool observed
the change in 0.06 and 0.07 seconds. The probes reported OPcache disabled in
both pools, and the fixtures were removed. This observation does not establish
OPcache revalidation or performance with caching enabled.

The update receiver and overview now report the wall-clock time of the last
successfully processed update, excluding inbox waiting. The observation is
kept in memory, contains no message data, and resets on worker restart. Focused
[CI run 48601558304](https://github.com/mehrnet/t4panel/actions/runs/48601558304)
and [full CI run 48601558335](https://github.com/mehrnet/t4panel/actions/runs/48601558335)
passed for `f8bf0f8`. The checksum-verified receiver files were installed after
the two inboxes drained, with a copy of the previous receiver retained; the
agent, scheduler and router stayed running. Both test-bot workspaces and update
statuses passed after restart. The tested web artifact was deployed as Worker
version `bc70137a-1778-4f8d-9a12-f779959f70a7`; its 44 current and retained
assets and the database SPA route matched. No real update was sent by the
rehearsal. A later read-only status check on 2026-12-11 observed a successful
update for `8863203143` taking 562 ms after dispatch, with no queued or
uncertain updates. This does not inspect content or confirm a user-visible reply.

On 2026-12-11 the checksum-verified `8270d6f` agent and Git-history bridge
replaced the `8b7e32c` agent on `pizza-next`, following the exact-artifact
isolated upgrade and rollback in [run 48762401726](https://github.com/mehrnet/t4panel/actions/runs/48762401726).
The root-owned Git mapping and database bindings still named only the two test
bots. The switch held both bots' cooperating lifecycle and agent mutation locks;
the scheduler, update receiver and router stayed active. Both histories and
cross-bot denial passed locally and through public HTTPS. The old release and
bridge remain available for rollback. Afterwards both lifecycle states were
running, and each inbox had zero queued, leased or uncertain updates. The
second bot still had ten historical unverified receipts; these were preserved.
Scheduler counters showed no failed or interrupted runs at the observation.
This check did not send a Telegram message or establish a user-visible reply.

On 2026-12-12, the verified `f88f945` agent and Git bridge replaced `8270d6f`
after [full CI](https://github.com/mehrnet/t4panel/actions/runs/48818379911)
and an [isolated exact-artifact upgrade/rollback](https://github.com/mehrnet/t4panel/actions/runs/48932328857).
The deployed executable SHA-256 is
`0ce10d129a02b30fe3158e2f7cb0a313fb2dd1abc6f5ef14303c43cb61ea7e36`.
Before the switch, a read-only, network-isolated sidecar checked both live Git
statuses and historical-file previews without changing either index. The
switch held both bots' cooperating control, lifecycle and mutation locks.
History, changes, file preview, peer denial and unauthenticated denial passed
locally and through public HTTPS. Both lifecycle states remained running; both
inboxes reported zero queued, leased or uncertain updates. The scheduler,
update receiver and router stayed active. The old release and bridge are
retained under `/opt/t4panel-agent/releases/8270d6f` and
`/root/t4panel-artifacts/f88f945/rollback`. No Telegram messages were sent.
These observations do not prove a user-visible reply, a current full backup,
or a write-aware rollback.

On 2026-12-12, the checksum-verified `824b603` executable replaced the
`f88f945` agent and the still-running `02816b3` scheduler on `pizza-next`.
Full [CI](https://github.com/mehrnet/t4panel/actions/runs/48935557523) and
exact-artifact upgrade/rollback rehearsals against both baselines
([scheduler](https://github.com/mehrnet/t4panel/actions/runs/48937873610),
[agent](https://github.com/mehrnet/t4panel/actions/runs/48937876722)) passed.
The executable SHA-256 is
`6f5256d661efd01c661654195b5f3dca6ebfb5675385f8209b43831f4266cbda`.
Before switching, D1 placement, the two-bot roster and both running states were
checked. The switch held cooperating scheduler, lifecycle, agent mutation and
PHP execution locks, and rejected active cron descendants. It restarted only
the agent and scheduler; update receiver and router PIDs stayed unchanged.
Afterwards both lifecycle states were running, queued/leased/uncertain inbox
counts were zero, and owner Git operations, peer denial and unauthenticated
denial passed through public HTTPS. The previous scheduler and agent releases
remain under `/opt/t4panel-agent/releases/02816b3e34075485f876b3dda151ee52caba0750`
and `/opt/t4panel-agent/releases/f88f945`. The operator switch has ordinary
failure rollback, but no crash journal; inspect actual process hashes and the
current link after a host failure. No Telegram message was sent.

Later on 2026-12-12, the `198c126` panel agent replaced `824b603` on
`pizza-next` after [full CI](https://github.com/mehrnet/t4panel/actions/runs/48945013131)
and the [exact-binary upgrade, scheduler and session rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48947104788).
The executable SHA-256 is
`dc323f2c113f22a7cfdd39e7f2ed9b1d5030d14102527e56321187df8bac3326`.
Only the two approved bots were enrolled for session revocation with zero
cutoffs, preserving their sessions. The agent and dependent control sockets
were restarted while both bots' cooperating control, lifecycle and mutation
locks were held; the scheduler, update receiver and router PIDs did not
change. Their PHP sockets were reachable, both local webhook registrations
matched with zero pending Telegram updates, and peer and unauthenticated Git
access were denied afterwards. No real session was revoked or Telegram
message sent. This does not establish a user-visible bot reply.

The zone now pins its agent executable and persists bot-scoped session
cutoffs. Never restart an older agent that ignores those cutoffs, or recreate
missing cutoff state. Cutoff transfer between zones and coordinated credential
rotation remain unfinished; the switch itself is not crash-journaled. See
[session revocation](session-revocation.md) before any recovery or migration.

Later on 2026-12-12, the checksum-verified `428c1e4` agent replaced `198c126`
after [full CI](https://github.com/mehrnet/t4panel/actions/runs/48954952667)
and [exact-artifact upgrade, rollback and session rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48961431145).
The archive SHA-256 was
`7741dbefd4eb0aa9e04baec7cc5484b076a501c173652959e5d1070b8f82cbf0`;
the installed executable SHA-256 is
`4c9e7a9c3f277eb20162d1130c7d507e751661f28e4bfcbecf58eca38d8184ea`.
The private operator helper held both bots' cooperating control, lifecycle and
agent mutation locks, retained their revocation state and checked preexisting
sessions. Only the agent and dependent control sockets were restarted; the
scheduler, update receiver and router PIDs remained unchanged. Both bots were
running, their PHP sockets were reachable, both local webhooks matched with
zero pending updates, and owner Git operations, peer denial and unauthenticated
denial passed over public HTTPS. The helper's root-owned journal is
`/root/t4panel-artifacts/session-relocation-428c1e4/agent-upgrade.json`.
It records stages and supports ordinary failure rollback to `198c126`, but
does not automatically resume a crash-interrupted switch. Reconcile the pin,
current link, journal and running process before manual recovery; never reset
the cutoff state. No Telegram message was sent. The access gate, epoch fence
and cross-zone session exchange remain disabled, and these checks do not prove
a user-visible reply or a complete migration protocol.

A later read-only check on 2026-12-12 found both approved bot placements `live`
on `pizza-next` in the primary D1 database. Each registered panel database
account authenticated and had exactly the expected database-scoped grants at
that instant, without an active role or additional grants. Neither account's
name matches the generated-account format; the newer uninstalled candidate
can accept existing names only with a verified agent registry and database
socket. That first check did not inspect bot data, verify runtime credentials,
enumerate all other writers or change any account. A later read-only check
using the checksum-verified `e4e007e` offline artifact confirmed the first
test bot's literal runtime config and scoped grants, as well as the running
agent's journal, registry, worktree and database-socket views. It did not
prove that PHP-FPM or every runtime path uses that config. Do not apply the
account-fence candidate to these live bots based on these observations.

Later on 2026-12-12, the existing `428c1e4` agent was restarted with its
tracked SQL write journal enabled for both test bots, after
[isolated rehearsal 48970452160](https://github.com/mehrnet/t4panel/actions/runs/48970452160).
The operator held both bots' cooperating control, lifecycle and mutation
locks; the scheduler, update receiver and router kept their PIDs. Existing
sessions, public Git access, cross-bot denial, reachable PHP and matching
webhooks passed after the switch, with zero pending updates reported. Each bot
completed a zero-row tracked database update and the same operation ID returned
the saved result on retry. The private rollout record and probe operation IDs
are under `/root/t4panel-artifacts/journal-enable-428c1e4`; the active journal
and drop-in must be preserved. The 512-operation per-bot quota, live journal
backup and cross-zone transfer remain open. No customer deployment or old
Pizza domain was changed; no Telegram message was sent. See
[tracked writes](tracked-sql-writes.md).

The two test bots were later cold-backed up one at a time with the
checksum-verified `3f929cd` tools, including each bot's retained write
journal. They resumed and both reported reachable PHP, active schedules,
matching webhooks and zero pending updates. Each new set and its encrypted,
reopened copy passed a constrained restore of Git, SQL and the inbox. Public
owner Git access and cross-bot and anonymous denial passed afterward. Encrypted
copies were checksum-matched off-zone; their age identity and HMAC key remain
separate. These point-in-time sets omit Telegram and session state and cannot
authorize a live restore or migration. The old Pizza domains and customer
deployments were not changed. See [test-bot backups](test-bot-backups.md).

The subsequent `744000b` test-only captures also recorded session-revocation
state under the selected bot's lock and enrollment seal. Each test bot was
captured separately, resumed, and its original and encrypted reopened set
passed a contained restore. The encrypted copies matched their off-zone
copies; temporary key, recovery directories and verifier containers were
removed. Both bots reported healthy PHP, schedulers and webhooks with zero
pending updates, and owner Git and isolation checks passed. Session snapshots
can become stale after capture, and Telegram-local state, external-writer
fencing and a safe live handoff remain open.

On 2026-12-12, a checksum-verified operator package switched the test-zone
agent from `428c1e4` to `819fc2e` with the journal-import startup guard and a
durable switch record. The exact binaries, packaged driver and interrupted
recovery were exercised on disposable systemd in
[run 48988724803](https://github.com/mehrnet/t4panel/actions/runs/48988724803).
After the live switch, the settled recovery check passed, the scheduler,
update receiver, Caddy and MariaDB kept their PIDs, and both bots reported
running, reachable PHP, active schedules, matching webhooks and zero pending
updates. Owner access, peer denial, existing sessions and retained journal
records were checked. No Telegram message was sent; the importer, access gate
and cross-zone activation are not enabled. The root-only operator and switch
record paths and the older-agent restriction are in
[live journal imports](live-journal-import.md).

On 2026-12-12 the user confirmed that both `@aex_test_2_bot` and
`@aex_test_1_bot` replied to `/start` on this zone. The update workers also
reported recent successful completions; their message content was not read.
This verifies the observed replies, not every package feature or a complete
cross-zone rollback.

The shared scheduler was restarted on 2026-12-12 with a checksum-pinned
`824b603` executable and the `c9a71ca` runner. The pin prevents the scheduler
from silently changing versions when the agent's `current` link changes.
Its persistent output directory contains separate root-owned, agent-readable
files for the two bots; both completed a scheduled run after the change. The
update receiver, router, agent, Caddy and MariaDB kept their PIDs. The
one-off operator and verified rollout record remain under
`/root/t4panel-artifacts/scheduler-output-c9-wBcokkAb`. The exact scheduler,
pin, isolated PHP output and a surviving child across a restart passed
[GitHub Actions run 48999677803](https://github.com/mehrnet/t4panel/actions/runs/48999677803).
The zone agent subsequently switched from `819fc2e` to `4347ba6`. Full
[agent CI](https://github.com/mehrnet/t4panel/actions/runs/48998775878)
and the [exact-binary systemd rehearsal](https://github.com/mehrnet/t4panel/actions/runs/49031874650)
passed. The rehearsed and installed executable SHA-256 was
`a3b0a9c5d996eaa94a16464138638dbde6ec17dffa11c2f54244fea707001090`.
The operator recorded `verified` in the matching digest directory under
`/root/t4panel-artifacts/guarded-upgrades`. Its recovery command confirmed
the active candidate. The existing guard protected the journal throughout.
Both owner reports matched the corresponding private log. Both rejected
the peer's session and returned reachable PHP, active scheduling, matching
webhooks and zero pending updates. Two simultaneous reads per bot succeeded.
The operator also verified that shared processes kept their PIDs.
The user confirmed that both bots replied to a real Telegram message.

## Public web route after a restricted-umask start

On 2026-12-12 both test hostnames returned HTTP 503. Nginx logged permission
denied while opening existing root-owned readiness markers. Their mode was
0600 after the previous lifecycle operations. The routing manifest listed
both bots as ready, so that manifest alone could not detect the outage.

Under the readiness lock, the operator checked each marker's identity,
ownership, contents, lifecycle drain state and applied policy, then restored
mode 0644. The deployed helper now explicitly sets this mode before atomic
publication, including rollback, and repairs existing restrictive markers on
enable. The installed helper SHA-256 is
`ad40aaf88bc5a71267b0e40aeeca209c6107d286c2b6ddb15e74ded72c4ce964`.
Its prior copy is under `/root/t4panel-artifacts/router-ready-U4ReZZse`.
The [systemd ingress rehearsal](https://github.com/mehrnet/t4panel/actions/runs/49032978640)
exercised restrictive umask, existing-marker repair, rollback, Nginx and Caddy.

Both public `/app` paths redirected to `/app/` and returned HTTP 200 there.
A public font from each host matched that tenant's on-disk file byte for
byte. A temporary PHP probe per host returned the expected nonce and selected
PHP-FPM version (8.5 for `8863203143`, 8.2 for `8973044179`); both probes
were removed. Both shared cron jobs last exited zero. No DNS change or bot
restart was required.

## Remaining work before customer migration

Finish integrated fresh-bot provisioning, general per-bot PHP version control and
runtime supervision; verify unmodified package behavior, broader Telegram
outgoing requests and local-file access;
complete the durable webhook and
scheduler handoff, backups, isolated restores, write-aware rollback,
monitoring, operator controls and representative capacity tests. Rehearse
only the authorized test bots first, including recovery and pending updates.
Do not point the original Pizza domains at this zone or migrate customer
bots until feature parity and migration readiness are established and the
customer rollout is separately authorized.
