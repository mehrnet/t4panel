# Stopped test-bot backup operations

**Verification safety:** the older direct verifier runs restored SQL and Git
with host-root privileges. Run it only on disposable infrastructure. The
contained verifier described below is the preferred test-zone path; it still
shares the host kernel and is not a substitute for an independent host.

The operator-only backup candidate is restricted to `8863203143` and
`8973044179`. It stops one running bot under its lifecycle lock, captures its
worktree, Git history, private files, SQL and durable update inbox, and resumes
it on ordinary success or failure. It checks the selected bot's sealed agent
mutation fence, runtime and scheduler locks, database table read locks, source
directory, agent identity and database registry throughout capture. Database
charset, collation and base-table count are authenticated with the set.
The newer optional formats also include the bot's retained tracked-write
outcomes while its agent mutation fence is held, and can include enrolled
session-revocation state under the bot's session lock. Older sets do not
include those records.

New receipt schemas 5–7 also authenticate a bounded inventory of table, view,
trigger, procedure, function, event and sequence names and exact per-table
row counts. Only counts and digests, not object names, appear in the receipt.
The contained verifier re-inventories the isolated restore and rejects missing
or unexpected objects and changed per-table row counts. Older sets remain
readable but cannot be checked against information they never captured. These
checks do not compare row values, object definitions, or prove that external
writers were fenced. Row counting adds database work while the bot is stopped
and has a bounded timeout.

The stopped-backup read fence currently rejects databases containing sequences
or unrecognized table types, including system-versioned tables. A disposable
test showed that a sequence can advance while its table has a read lock.
System-versioned history also needs explicit dump and restore support; see
[MariaDB's versioned-table documentation](https://mariadb.com/docs/server/reference/sql-structure/temporal-tables/system-versioned-tables).
Do not bypass these rejections or interpret an older set as evidence of a safe
backup for these types.

The candidate does not include local Telegram server state, does not fence
privileged external writers, and cannot detect a schema change that is made
and reverted between checks. It is not a migration or rollback authorization.
The stored SQL is for a trusted isolated restore; it is not an owner-upload
format. A forcibly killed backup process or host failure may leave the bot
stopped: inspect its lifecycle, route, locks and the destination before
resuming or retrying. Do not silently overwrite an existing capture or key.

The newer candidate records a protected per-bot operation before
stopping it and records the exact stopped lifecycle state. After an
interruption, inspect `/var/lib/t4panel-test-backups/journal/<botId>.json`
and the bot's status. The operator can then invoke
`recover-test-bot-backup.py <botId> <operationId>` from the checked artifact.
It resumes only a matching, unchanged stopped state, or clears a record when
the bot is already running. A different state, missing stopped-state identity,
unresolved transition or changed journal fails closed for manual inspection.
It does not delete any partial staging files or establish that a backup was
published. There is no automatic recovery service.

On 2026-12-10, focused [CI run 48639197510](https://github.com/mehrnet/t4panel/actions/runs/48639197510)
passed for `146a9f45e3b16876fa81e9a5d2184db37c647304`. The tested archive was
checksum-verified and extracted under `/root/t4panel-artifacts/146a9f4` on
`pizza-next`. Two sets were captured under `/var/lib/t4panel-test-backups/sets`:

- `8863203143-8f560a441d5d9454ebaa2de7ae8d0add`: 29 base tables.
- `8973044179-3bafe415f2e225d74f332170544c19dc`: 72 base tables.

Both have `utf8mb4_unicode_ci` defaults and passed Git integrity checks in
separate scratch restores. The scratch services had no network, could not
access the live MariaDB socket, and used a private scratch directory and
service-private temporary paths for writes. Both restored inboxes had no queued
or leased updates at capture.
The test bots resumed and cross-bot access denial was verified afterward.
Their private copies and authentication key were also copied to this
operator's local private t4panel data directory and compared to the zone by
SHA-256. Preserve the separately stored key: without it, the sets cannot be
authenticated. The sets are authenticated, not encrypted, and contain private
bot data; keep both the sets and key in protected storage.

The source set is point-in-time state. A later write, update or scheduler run
makes it stale. Owner-facing downloads, scheduled backups, restore workflows,
Telegram state handoff, write-outcome tracking and a tested reverse migration
remain to be implemented before customer migration.

The two later sets listed below were also encrypted, recovered and checked in
the contained verifier using the operator-only procedure in
[encrypted test backups](encrypted-test-backups.md). Their original plaintext
copies remain; encryption does not make these historical captures current or
include Telegram state.

Focused [CI run 48641822033](https://github.com/mehrnet/t4panel/actions/runs/48641822033)
tested the `c4b87b7` journal and recovery using a killed synthetic backup,
including a live peer and changed or ambiguous lifecycle states. The exact
artifact was checksum-verified under `/root/t4panel-artifacts/c4b87b7` on
`pizza-next`. An already-running synthetic recovery record was cleared for
`8863203143` without changing its state; a journaled cold capture then resumed
the bot and restored 29 tables and Git history in a network-isolated scratch
instance. The peer remained running, both workspaces passed, and the journal
was empty afterward. The newer set is
`8863203143-d3b5ef3631f6502576e879cdd193f387`; its private off-zone copy was
also checksum-verified. No live process was forcibly interrupted.

The subsequent `130d5cc` candidate adds a best-effort bot resume if the
journal's resume-phase write fails and validates database names before
metadata queries. Focused [backup CI run 48643158550](https://github.com/mehrnet/t4panel/actions/runs/48643158550)
and [database-fence run 48643158560](https://github.com/mehrnet/t4panel/actions/runs/48643158560)
passed, including the injected journal failure and invalid SQL identifiers.
The exact artifact was checksum-verified and staged under
`/root/t4panel-artifacts/130d5cc`; it authenticated both existing sets and
rejected an invalid identifier during a read-only preflight on the zone. No
live cold capture has used this newer artifact.

The `3b0b9b4` test-bot candidate serializes captures using the same protected
destination directory and checks available space before stopping a bot. It
requires at least 4 GiB plus 64 MiB free at preflight, including a 1 GiB
reserve. SQL dumps are capped at 512 MiB, compressed archives at 2 GiB and
inbox snapshots at 1 GiB. It rechecks the reserve during the dump, archive
write and inbox copy. These limits apply to this operator-only candidate, not
to all offline tools or a future customer backup product. Older helpers,
different destination directories and other filesystem writers do not take
this lock; concurrent writes can still consume the reserve between checks.

[Focused CI run 48716646221](https://github.com/mehrnet/t4panel/actions/runs/48716646221)
exercised low space, concurrent capture, all three size limits and a reserve
failure during a dump. The exact artifact was checksum-verified under
`/root/t4panel-artifacts/3b0b9b4` on `pizza-next`. A synthetic low-space
preflight left both bots running; a subsequent bounded `8973044179` capture
resumed the bot and restored its 72 tables, original collation and Git history
in network-isolated scratch MariaDB. Its set is
`8973044179-813739200d5a5cba5b52fa16bc04a3f9`; a private off-zone copy was
checksum-verified. Both workspaces and cross-bot denial passed afterward.

The `8159ed1` isolated verifier also serializes restores that share one scratch
directory. It checks for the same initial 4 GiB plus 64 MiB free, then checks
the 1 GiB reserve during archive staging, extraction, Git checks, database
initialization and SQL import. A helper process is terminated if a check fails;
the disposable database and temporary restore are cleaned up on ordinary
failures. The archive's uncompressed working tree can exceed the initial
headroom, and database growth is not capped. Other scratch directories, older
helpers and unrelated filesystem writers do not take this lock; a fast writer
can still consume the reserve between checks. A host failure or forced kill
can leave scratch files for an operator to inspect and remove.

[Focused CI run 48718186509](https://github.com/mehrnet/t4panel/actions/runs/48718186509)
and [full CI run 48718186426](https://github.com/mehrnet/t4panel/actions/runs/48718186426)
passed for `8159ed1`. The focused run exercised normal restore, concurrent and
low-space rejection, extraction failure and an interrupted synthetic SQL
import, including cleanup of both the
import process and disposable database. The exact artifact was checksum-verified
under `/root/t4panel-artifacts/8159ed1` on `pizza-next`. A simulated low-space
preflight failed before extraction, and the existing `8973044179` set above
then restored 72 tables, its database defaults and Git history under a
network-isolated service. Both test bots remained running. The scratch directory
contained only its protected lock afterward. This was an isolated verification,
not an activation or a new backup.

On 2026-12-11, the separately retained off-zone copy of
`8863203143-d3b5ef3631f6502576e879cdd193f387` and its separately stored key
were copied into a new private rehearsal directory on `pizza-next`. The same
verified `8159ed1` artifact authenticated and restored that copy in a
network-isolated scratch database, with 29 base tables, the recorded database
defaults and valid Git history. The scratch restore and temporary copies were
removed; the original off-zone copy and key remain. Both live bots and shared
services remained running. This demonstrates that those retained copies can be
read, but is not an independent-host failover, a fresh snapshot, or a Telegram
state recovery.

## Contained test-bot verification

The `b2e5fe3` verifier image and launcher passed a synthetic restore and
container-boundary rehearsal in [CI run 48764942947](https://github.com/mehrnet/t4panel/actions/runs/48764942947).
The launcher authenticates the selected stopped-bot set before starting a
container. It mounts that set and its key read-only, provides one private
scratch directory, and uses no container network, a read-only root filesystem,
no Linux capabilities, no new privileges, and limits of one CPU, 1 GiB memory,
128 processes and ten minutes. The command reports database defaults and table
count, Git integrity and inbox counts without returning backup contents. It does
not include local Telegram state or authorize activation.

The image archive SHA-256 was
`4f0a6930435a089a57c317dad6a412c99aa44851d497aabbf802ebbe5777f1c7`.
CI's tested image reference was a multi-platform manifest; the zone's loaded
platform image ID was
`sha256:bb3d74c4ac931a363097bd4c56663e94dd4c04c0f6d32b6c9d8def6457ea63ef`.
The archive's configuration digest and uncompressed layer identities matched
the loaded image, and its revision label matched `b2e5fe3`. Both existing
`8863203143` and `8973044179` sets were verified on `pizza-next` with 29 and
72 tables and intact Git history. The scratch directory retained only its
capacity lock, no verification container remained, and both bots and shared
services stayed running.

Use the newer checksum-verified operator tools under
`/root/t4panel-artifacts/f5de049/tools/scripts`, a root-owned private scratch
root and the exact verified platform image ID when invoking
`verify-test-bot-backup-container.py`. The image is a local CI artifact; the
launcher refuses image tags and does not pull from a registry. The older direct
helper now requires an explicit `--unsafe-host` outside a contained runtime;
that check is a guard against accidental use, not proof of isolation.

The `b2e5fe3` container shares the host kernel and is not equivalent to a separate
machine. Its disk reserve is checked but scratch-disk growth is not strictly
capped, and unrelated writers do not take its lock. An interrupted or
unreachable Docker daemon may leave a private scratch directory for inspection;
do not remove it while a verification container might still be using it. The
backups and keys are authenticated, not encrypted. These restores use old
point-in-time captures and do not test a live handoff, external writer drain,
Telegram state recovery, or a customer-facing backup and restore workflow.

The newer `9872cb0` packaged verifier passed
[CI run 48806723838](https://github.com/mehrnet/t4panel/actions/runs/48806723838),
including a killed launcher, automatic cleanup of its recorded container,
concurrent-run rejection and tmpfs exhaustion. The exact image and tools were
checksum-verified and staged under `/root/t4panel-artifacts/9872cb0` on
`pizza-next`; the platform image ID is
`sha256:2ebb0921b20abf577c71a1d436b6e6e18423998a6dab2eb98fa30f673714e5d1`.
It again restored the two existing sets with 29 and 72 tables and intact Git
history. Both bots and the shared services remained running, and no verifier
container or in-flight journal remained afterwards.

This version mounts no writable host scratch inside the container. Its 5 GiB
tmpfs is charged to a 1 GiB container memory limit with swap disabled; a zone
probe confirmed those cgroup settings. The actual space available for a
restore is smaller than 1 GiB because MariaDB, Git and the verifier share the
same memory limit. A larger restore can fail or be killed within the container;
it is not silently retried with more resources. The launcher serializes its
own versions through a protected global lock and records each container before
starting it. A later invocation cleans up a recorded orphan; an unrecognized
verifier container is left for inspection. The older `b2e5fe3` launcher does
not participate in this lock and should not be run concurrently.

The `4365c2b` candidate removes the authentication-key bind mount. The
operator launcher reads and authenticates the key on the host, then passes it
to the verifier over stdin; it is not placed in the container arguments,
environment, filesystem, or returned report. Its packaged synthetic checks
passed in [run 48808631634](https://github.com/mehrnet/t4panel/actions/runs/48808631634),
and the independent stopped-backup checks passed in
[run 48808631370](https://github.com/mehrnet/t4panel/actions/runs/48808631370).
The checksum-verified image and launcher under `/root/t4panel-artifacts/4365c2b`
restored both test sets on `pizza-next` with 29 and 72 tables and intact Git
history. Both bots and the shared services remained running; no verifier
container or in-flight journal remained.

The key is still held in the verifier process memory while SQL and Git run in
the same container. Container isolation is not a guarantee against arbitrary
code in that container or a shared-kernel attack. The later version below adds
a process-memory protection check.

The `f5de049` verifier additionally marks the key-holding verifier process as
non-dumpable before it reads the backup or starts Git and SQL. The packaged
[CI run 48809947597](https://github.com/mehrnet/t4panel/actions/runs/48809947597)
confirmed that an unprivileged child in the same container cannot open the
parent's process memory. The checksum-verified image and tools under
`/root/t4panel-artifacts/f5de049` restored both test sets on `pizza-next` with
29 and 72 tables and intact Git history; both bots and shared services remained
running. Its loaded platform image ID is
`sha256:b44f3b327a7849dc6f444b41125e326358bcb2f3ff22b52ebd9331b4afbc3956`.
The authentication key is still present in the verifier's own memory while it
checks the backup. A container shares the host kernel, and protection from
same-container process inspection is not proof against an exploit of the
verifier itself or a privileged host process.

## Journal-aware test-bot captures

The optional journal-aware operator mode captures the selected bot's retained
write records in the same authenticated set as its stopped worktree, SQL and
inbox. It checks the running agent, journal lock, session-root configuration,
zone, database registry and socket, worktree view and the held sealed mutation
lock. A newer set uses receipt schema 3 and binds `journal.json` to the bot,
zone and operation using a derived HMAC key. Earlier schema 1 and 2 sets
remain readable. The journal includes outcomes and query digests, not SQL.
It must not be used to replace newer journal state.

[Rehearsal 48975727720](https://github.com/mehrnet/t4panel/actions/runs/48975727720)
used the exact installed agent, disposable MariaDB and the packaged tools. It
exercised peer access, changed history, agent restart, an unheld fence, ordinary
failure recovery, encryption and a synthetic restore. The
[contained verifier](https://github.com/mehrnet/t4panel/actions/runs/48975301051)
tested the new format and its sandbox. The `3f929cd` tools archive SHA-256 is
`21a978e11697c95c148209d3becef89ee22308a3297c27f3228ef2751c667f7e`;
the exact artifact is staged at
`/root/t4panel-artifacts/journal-backup-3f929cd` on `pizza-next`.
The contained verifier tools and image from `06c1695` are staged under
`/root/t4panel-artifacts/verifier-06c1695`; the loaded platform image ID is
`sha256:36d71b2fec01a344ff95b7c1a3f9ed121e5dde2557ee63272b83858fb717d539`.

On 2026-12-12, these test-only sets were captured one bot at a time:

- `8863203143-5da3822eefcd4b84eb6fce37b2457516`: 29 base tables.
- `8973044179-f0ef5e3044cdb27f0ced4917a496884d`: 72 base tables.

Both have `utf8mb4_unicode_ci` defaults, an empty captured inbox and one
completed retained write record. Each original set and its encrypted, reopened
copy passed the contained Git and database restore. Both bots resumed; PHP,
scheduler, webhook observations, public owner Git access and peer denial
passed. There were no pending updates at the subsequent check. The original
plaintext sets are under `/var/lib/t4panel-test-backups/journal-aware-3f929cd`;
they have not been deleted. Each set becomes stale when the bot runs again.
The procedure does not capture Telegram-local state or session-revocation
state, fence all privileged writers, or authorize a restore or migration.

The supported operator invocation is the existing stopped-bot command with
`--journal`, `--zone` and `--session-root` supplied together. Check the actual
agent hash, registry, placement, available space, recovery journal and both
bots' health before using it. The tool is restricted to the two approved test
bots; it is not an owner-facing or scheduled backup feature. A host failure or
forced kill can require the documented lifecycle recovery and inspection of
any published or partial set.

## Session-aware test-bot captures

With `--session-seals` added to the journal-aware invocation, receipt schema 4
also authenticates `session.json`. The selected session-state lock and
enrollment seal are checked while the backup is captured. This records the
cutoff and latest observed issuance at that time; it does not apply or merge
them during verification. A later revocation or issuance makes the snapshot
stale. Never overwrite newer session state with a backup or use it to bypass
the required ownership and access fences.

The checksum-verified `744000b` tools passed the
[exact installed-agent rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48977360963),
including blocked revocation during capture, changed state, a replaced lock,
agent restart, peer access, encryption and a synthetic restore. The
[contained verifier](https://github.com/mehrnet/t4panel/actions/runs/48977361113)
passed older and new set formats. The backup archive SHA-256 is
`754b60e3754230d60988acfcbc3553fe2fe95e5cb31d5aa86ef71f44d68614ff`.
The exact tools are staged under `/root/t4panel-artifacts/journal-backup-744000b`;
the verifier tools and image are under `/root/t4panel-artifacts/verifier-744000b`.
The loaded verifier platform image ID is
`sha256:529b144d7ab3a9cf6ffc1766127a4e3ed34768f541f428d1b941d823a01403f8`.

On 2026-12-12, these test-only sets were captured and restored in the
constrained verifier, then encrypted, reopened and restored again:

- `8863203143-bb1a341c93895c2e9c1bbdcd13eab64f`: 29 base tables.
- `8973044179-bcf4dacf606aeca963ebf13c4f405db1`: 72 base tables.

Both include their journal and session observations, Git history and an empty
captured inbox. They are stored under
`/var/lib/t4panel-test-backups/session-aware-744000b`; those originals remain
plaintext. Both bots resumed, with reachable PHP, active schedules, matching
webhooks and zero pending updates at the subsequent check. Public owner Git
access and cross-bot and anonymous denial passed. These sets still omit
Telegram-local state, do not fence all external writers, and are not live
restore or migration authorization.

## Inventory- and row-aware test-bot sets

On 2026-12-12, the exact `572a3e3` backup tools passed
[installed-agent CI](https://github.com/mehrnet/t4panel/actions/runs/48992211374)
and the matching [contained verifier](https://github.com/mehrnet/t4panel/actions/runs/48992211397).
The backup tools archive SHA-256 is
`c46ffa39e1351bcd05fb978699535f81377a219fc95cf876298131a672fd8efa`; the
verifier image archive SHA-256 is
`6ead8126bb825252b76a81c4296a31c07c23d7c05d9186510dca1e9cc23c6889`.
They are staged under `/root/t4panel-artifacts/backup-inventory-572a3e3-fWXQ5LGj`;
the loaded verifier image is
`sha256:137db3355c6e6951d2c6ceadcc88c8d1deadd36d29be8cf0f36e8a0f03dbe90c`.

Each bot was cold-captured and resumed separately. Its original set and its
encrypted, reopened copy passed the contained restore, including Git, inbox,
journal and session observations, object inventory and per-table row counts:

- `8863203143-a8ef646e5f94395337f94c66bf7d650a`: 29 tables, 4,842 rows.
- `8973044179-859f0be4f7e82d36f0728d19eebf9440`: 72 tables, 1,460 rows.

Both captured inboxes were empty. Originals remain plaintext under
`/var/lib/t4panel-test-backups/inventory-572a3e3`; encrypted copies are under
`/var/lib/t4panel-test-backups/inventory-572a3e3-encrypted` and the operator's
private local recovery directory. The off-zone ciphertexts matched by checksum;
temporary zone key copies and reopened plaintext were removed. The two keys and
off-zone copies still share one workstation, so this is not independent key
custody or a fresh-host recovery. The sets exclude Telegram-local state and
become stale as soon as the bots resume. Owner-facing backup and restoration,
an external-writer fence and a live migration protocol remain open.

## Resume with working public routes

The 2026-12-12 capture used the backup package from
[run 49033298694](https://github.com/mehrnet/t4panel/actions/runs/49033298694)
with the active `4347ba6` agent. The archive SHA-256 was
`cb893841da35f76898d1807b266b78d68f927cfce7c82fe95a72ec29dbc67ca4`.
This package carries the corrected router readiness helper. Use this version
or a tested successor when resuming either bot. An older archive can recreate
unreadable markers independently of the installed lifecycle service.

Both test bots were captured separately under umask 0077. Before and after
each capture both public app pages returned HTTP 200. Each resumed marker had
mode 0644. The contained verifier restored Git and SQL and checked journal,
session state, database inventory and row counts. The first bot had 29 tables
and 4,842 rows, the second 72 tables and 1,463 rows. Both later reported
reachable PHP, active schedules and matching webhooks with zero pending updates.

The private records and tested tools are in
`/root/t4panel-artifacts/backup-0d72392-7LLLqYxn`. The plaintext and sealed
sets are in `route-resume-0d72392` and `sealed-resume-0d72392` under the zone
backup root. Each ciphertext matched its separately downloaded workstation
copy under `encrypted-resume-0d72392`. The restore used the plaintext sets.
These captures exclude Telegram-local state and external writer fencing.
