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
authenticated. Both the sets and key contain or protect private bot data.

The source set is point-in-time state. A later write, update or scheduler run
makes it stale. Owner-facing downloads, scheduled backups, restore workflows,
Telegram state handoff, write-outcome tracking and a tested reverse migration
remain to be implemented before customer migration.
