# Stopped test-bot backup operations

The operator-only backup candidate is restricted to `8863203143` and
`8973044179`. It stops one running bot under its lifecycle lock, captures its
worktree, Git history, private files, SQL and durable update inbox, and resumes
it on ordinary success or failure. It checks the selected bot's sealed agent
mutation fence, runtime and scheduler locks, database table read locks, source
directory, agent identity and database registry throughout capture. Database
charset, collation and base-table count are authenticated with the set.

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
