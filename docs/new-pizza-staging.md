# New Pizza staging zone

On 2026-12-09, `150.40.127.15` was prepared as a separate t4panel-only
staging zone. It does not own any bot, and the original Pizza domains,
production placements and shared Botsaz services were not changed. The zone
is not ready to replace Botsaz. Only the two approved test bots are in scope
for a later live rehearsal.

The host is a Debian 13 KVM VM with four vCPUs, 3.8 GiB RAM and a 50 GB disk.
It has an 8 GiB swap file in addition to its original 512 MiB swap partition;
both were active after a reboot. There were about 33 GiB free after setup.
Swap is disk-backed and does not replace physical memory. The host clock was
initially one hour fast; it was corrected, set to UTC and synchronized with
`systemd-timesyncd`. Capacity and backup headroom remain unverified.
The guest reports `vda` as rotational, which does not establish the provider's
physical storage type. On the otherwise empty VM, a short queue-depth-one
probe against disposable 64 MiB files issued 1,024 direct 4 KiB reads and
1,024 direct 4 KiB writes: approximately 3,073 read IOPS (0.596 ms p95) and
2,105 write IOPS including a final fsync (0.916 ms p95). These are momentary
guest-side measurements, not sustained swap or concurrent workload results;
the provider's caching behavior is unknown. The probe files were deleted.

## Installed staging services

The installed agent and router use the checksum-verified artifacts for
`02816b3e34075485f876b3dda151ee52caba0750` from successful
[CI run 48324413864](https://github.com/mehrnet/t4panel/actions/runs/48324413864).
The installed agent binary SHA-256 is
`eca8a5700db7e9095e1a2a5ee82d58d012bfc634c141cb25975cf44e0cafd168`.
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
  an empty database registry and sealed mutation fences are configured. Its
  writable filesystem scope was reviewed on this empty host before enabling
  the `CAP_CHOWN` drop-in needed to preserve file ownership. The capability
  applies to the agent's full writable scope; re-audit it if that scope changes.
- The dedicated Nginx router listens on `127.0.0.1:18443` with an empty,
  deny-by-default inventory. The agent's router policy watcher and the
  test-bot lifecycle socket are active. No tenant route is ready.
- The shared scheduler is active with an empty roster and a sealed journal.
  A shared PHP 8.5 master is running for the fenced test-bot standby pool.
- The candidate update receiver/dispatcher is running for the test-bot
  standby inbox. Its webhook has not been registered with Telegram;
  ownership checks remain necessary.
- MariaDB is local. PHP 7.4 and 8.1 through 8.6 are installed from the Sury
  repository, with 8.2 as the CLI default. The existing runtime expects
  `/opt/t4panel/php/<version>` for versions other than 8.2; root-owned links
  point those paths at the installed system binaries and CLI configuration.
  These links are a staging compatibility layout, not proof that the current
  pilot-specific version selector supports general tenant provisioning.
- The local Telegram Bot API runs at `127.0.0.1:48081` in local mode using
  the digest-pinned image in `deploy/t4panel-telegram-api.service`. Its root-only
  environment file holds Telegram application credentials; no bot tokens or
  bot state were copied. The data parent is root-private. Per-tenant access to
  locally downloaded files still needs a safe design and verification.

Caddy listens on public port 443. The separate staging hostname
`t4panel-pizza-next.mehrnet.com` is a new proxied record and uses a Cloudflare
Origin CA certificate, expiring on 2027-12-09. A configuration rule applies
strict origin validation to that hostname only; the existing zone-wide SSL
mode and other hostnames were not changed. Its Caddy admin API is a Unix
socket in a mode-0700 directory, and Caddy cannot read `/t4panel`. The IP
site uses an internally issued staging certificate. The staging zone is not
registered in the production `ZONE_ROUTES` secret or assigned to a bot.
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

The original bot remained active during these copies. Files and SQL were
captured at different times, the preview does not apply the original ACLs,
and neither Telegram state nor pending updates were transferred. This is a
preseed for isolated testing, not a consistent recovery point or an
authorized activation. No webhook, scheduler or public route points to it.
Take and verify a fresh drained copy before the actual cutover.

A separate standby copy now exists under `/t4panel/8863203143`, owned by its
dedicated runtime user. Its target database has separate scoped PHP and panel
accounts, and its configuration points to the new database and test hostname.
The agent can read the standby files and list all 29 tables through the staged
HTTPS endpoint with a test session. Its lifecycle is `stopped`, PHP execution
is fenced, the shared scheduler roster is empty, and the update receiver has
not been registered with Telegram. The update receiver and shared PHP 8.5
master are enabled at boot.

The new proxied hostname `8863203143.mehrnet.com` is routed to this server
with host-scoped strict origin TLS, while the original domains remain unchanged.
It returns HTTP 421 while no public route is ready. This hostname and the
target configuration are staging-only until the authorized bot's handoff.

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

## Remaining work before a cutover

Finish integrated fresh-bot provisioning, per-bot PHP version control and
runtime supervision; verify unmodified package behavior, local Telegram
outgoing requests and local-file access; prepare its owner-login placement;
complete the durable webhook and
scheduler handoff, backups, isolated restores, write-aware rollback,
monitoring, operator controls and representative capacity tests. Rehearse
only the authorized test bots first, including recovery and pending updates.
Do not point the original Pizza domains at this zone or migrate customer
bots until feature parity and migration readiness are established and the
customer rollout is separately authorized.
