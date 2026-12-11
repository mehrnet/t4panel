# Workspace operations in development

On `pizza-next`, both authorized test bots use live working trees with private
agent staging, scoped database bindings and a shared scheduler. The installed
agent and its staging permissions were verified on the test zone; see
[the staging record](new-pizza-staging.md). The original Pizza customer zone
has not been migrated. The remaining descriptions include older pilot and
uninstalled candidate observations, so check the version and zone they name.

The candidate agent stages live file replacements in the agent-owned
`.t4panel-agent-staging` directory directly beneath the worktree parent. Before
installing it, run `scripts/provision-file-staging.sh /t4panel t4panel-agent`
as root using the actual agent user. The helper requires root-owned,
non-writable ancestors and refuses to replace an unsafe existing directory.
The directory must remain on the same mount as the bot trees, mode 0700,
without a default ACL, and inaccessible to tenant identities. Saves, creates,
uploads and copies fail closed if it is absent or unsafe; reads do not depend
on it. Provisioning it is a separate operator step, and no existing
original-Pizza installation was changed by the earlier candidate rehearsal.
The agent also rejects staging when the worktree parent is owned by an
untrusted identity or writable by group or other users.
An owner can still view files when staging is unavailable; the candidate
reports editing unavailable until the staging checks pass. This does not
guarantee that a particular file's permissions permit an edit or copy.

Each newer agent registry uses a versioned private staging instance, locked
for the lifetime of the registry and its outstanding requests. File reads
check readiness without creating an instance or reclaiming files. When a file
mutation first creates an instance, the candidate attempts to reclaim at most
two recognized, unlocked abandoned instances, scanning at most 64 root entries
and removing at most 1,024 entries in total. It never follows symlinks or
crosses mounts.
An incomplete cleanup can continue on a later agent start. Older staging files
and unrecognized entries are intentionally left alone; they require a separate
reviewed recovery procedure. The agent logs counts of reclaimed and deferred
instances and whether its cleanup budget was exhausted, without file names.
These locks coordinate only agents using this versioned instance protocol and
do not fence PHP or other file writers.

With `ProtectSystem=strict`, grant the service write access to the common
worktree parent in its systemd configuration, as illustrated by
`t4panel-agent-file-staging.conf.example`. Replace `/t4panel` with the actual
parent where necessary. Separate writable bind mounts for each bot tree and
the staging directory are not sufficient: an atomic rename cannot cross those
mount boundaries, even when both paths have the same filesystem device. The
agent also rejects mount crossings while opening bot trees, so this layout can
make reads unavailable or prevent a static mapping from starting.
Granting the parent widens the service's writable mount scope; review the
agent's Unix permissions, tenant ACLs, subprocesses and optional capabilities
before using it. The recorded Pizza agent currently has separate writable paths
for the pilot tree and old edit directory, so it cannot use this candidate
without an explicit, independently rehearsed configuration change.
Inspect all inherited `ReadWritePaths` entries and the running service's mount
namespace after any change. Adding the parent does not establish that an
existing nested writable path has been removed on every systemd version. If a
child remains a separate mount, the agent will reject it; carefully reset the
conflicting entries while retaining the other required writable paths, then
rehearse again. Do not infer this from device IDs or from a unit file alone.

This safeguards the replacement's staging path. Concurrent writes to the
destination by PHP or another external process are not serialized by the
agent's lock; operators must fence such writers when a coordinated snapshot
or a strict compare-and-swap is required. Direct rename and delete operations
also cannot prevent a concurrent process from changing the selected path.
The newer candidate serializes file mutations per opened worktree across
cooperating agent processes, so an unrelated bot's upload or copy does not hold
a process-wide file lock. A busy worktree returns HTTP 423 before changing the
requested file; owners can retry. Browsing remains available. The advisory lock
does not coordinate older agents, PHP, cron, direct external writers, or a
worktree replaced underneath an agent. The separate bot mutation fence remains
necessary for coordinated migration and recovery.

The features and deployment observations below were recorded at different
times. They are not a current inventory of Pizza: verify the installed agent,
its configured paths and database grants before relying on an operation.
Features described as newer candidates are not automatically live.

An uninstalled candidate preserves the original UID, GID, mode and POSIX ACL
on atomic live-tree file saves. If the agent cannot preserve ownership, it
rejects the save without replacing the original. It preserves bounded `user.*`
extended attributes and rejects visible unrecognized attribute namespaces and
special permission bits. File and directory copies also preserve bounded
`user.*` attributes and the directory default ACL, or reject unsupported
visible namespaces. Privileged attributes hidden by the kernel cannot be
verified by the unprivileged agent. This is a compatibility limit
for agents without permission to preserve ownership. The optional
`t4panel-agent-file-owner.conf.example` grants the agent and its descendants
`CAP_CHOWN` while bounding other capabilities. That capability can change the
owner of any file in the process's writable filesystem scope; it is not a
per-bot permission. Before using it, verify the actual sandbox, every writable
mount and tenant ACL, as well as all agent subprocesses. When this drop-in is
enabled, the PHP version probe requires `/usr/bin/setpriv` to clear ambient and
inheritable capabilities before executing PHP; it uses no PHP configuration.
No capability or file writer has been activated on Pizza by this candidate.

The pilot agent exposes `GET /v1/download/{bot}/{path}` for the pilot working
tree. It returns up to 10 MiB of binary content with attachment and no-cache
headers. The browser file-action dialog can download a selected file. The
existing path traversal, symlink and hard-link checks apply. The Pizza zone proxy allows `/v1/download/*` for the pilot.

`GET /v1/database/{bot}/export?table=...` downloads SQL for one selected
InnoDB table with a consistent data snapshot, up to 16 MiB and 10,000 rows. It includes the
table definition and rows, but excludes triggers, routines, events, views,
other tables, files, and Git history. Tables with generated columns or column
types outside the supported text, binary, integer, decimal, date, datetime and
time types are rejected. Restoring may require referenced tables to exist.
This is a table export, not a complete bot or database backup.

`POST /v1/database/{bot}/table-import` accepts an authenticated owner's
single-table t4panel SQL export, at most 16 MiB and 10,000 rows. Preview
validates the selected table, its column names, each row's data syntax, and an
integrity footer containing the row count and a SHA-256 digest. Older exports
without the footer cannot be imported through the panel. The digest detects
accidental changes; it does not authenticate who created the file.
New exports also include a fingerprint of column types, nullability, character
sets, collations and extra attributes. Import rejects mismatched fingerprints.
Older exports with an integrity footer but no schema fingerprint remain
importable with a warning; indexes, triggers and constraints are not compared.
An explicit apply inserts into an existing InnoDB table in one transaction;
it does not execute uploaded schema or other SQL and does not overwrite rows.
Conflicts roll back transactional changes. Triggers may still cause external or
nontransactional side effects. Preview reports imported rows whose primary
keys already exist at preview time; it cannot detect duplicate rows within the
file, other unique constraints or later changes, and does not simulate
triggers. Tables without primary keys cannot be checked. A timeout can leave
the outcome unknown.
This is a limited row import, not a general SQL import or complete bot restore.

CI runs the agent's database integration tests against a disposable MariaDB
server using `python3 scripts/test-mariadb.py`. The server uses a temporary
data directory and Unix socket, with networking disabled. The normal Rust test
command can run without MariaDB, in which case those database-backed cases do
not exercise a database.

The updated agent accepts an optional `q` parameter on the database table-list
endpoint. It performs a case-insensitive literal substring search across the
bot's database and returns exact filtered totals and pagination. The term is
limited to 512 UTF-8 bytes and cannot contain NUL. On older agents the web UI
falls back to filtering the current page and says so. The updated agent has not
yet been activated on Pizza; global search requires that rollout.

The updated schema response includes index columns and foreign-key columns in
addition to column definitions. It reports referential actions as unavailable
when the database account cannot read them. Results are bounded to 256 columns
and 512 index or foreign-key entries; larger results are rejected rather than
silently truncated. The web view remains compatible with older agents. The
extended schema response has not yet been activated on Pizza.

`POST /v1/database/{bot}/query` accepts a JSON object with `sql` and requires
an authenticated zone session belonging to that bot. It accepts a single
SELECT, INSERT, UPDATE or DELETE statement, or a supported CREATE TABLE,
CREATE [UNIQUE] INDEX, ALTER TABLE, DROP TABLE, DROP INDEX, TRUNCATE TABLE or
RENAME TABLE statement. Comments are rejected and one trailing semicolon is
permitted. Database and account administration statements are not accepted.
SELECT results are limited to 100 rows, 256 columns, and 1 MiB of cell content.
The database driver still receives each individual database row before the
agent can check that limit. Writes require explicit confirmation,
the pilot edit gate, and the bot account's database privileges; it runs with
strict SQL mode. MariaDB schema changes implicitly commit and may be partially
applied even if the statement reports an error; inspect the schema before
retrying. A timed-out write can have an unknown outcome, and rollback depends
on the table's storage engine. SELECT uses a
read-only transaction; database privileges remain the enforcement boundary.
This is not a complete SQL sandbox: server functions and allowed cross-schema
access depend on the configured database identity. Results are converted to
UTF-8 text; binary values may be rejected. Five-second timeouts do not guarantee
immediate termination of work already executing in the database server. The
schema-query agent is active on the separate `pizza-next` test zone as of
2026-12-10; that does not change the original Pizza deployment.

Both endpoints are deployed to the Pizza pilot. The Pizza pilot agent has a deployed `POST /v1/database/{bot}/rows` endpoint for transactional inserts
and optimistic, full-row conditional deletes. It requires an owner session, the
pilot edit gate, and database permissions. The database UI has SQL insertion
and a delete confirmation; the pilot database account has schema-scoped INSERT
and DELETE grants. Backup, restore, durable jobs,
management API credentials, and secure
cross-tenant provisioning remain open. Do not treat the SELECT endpoint as a
complete database manager or use it with a broad privileged account.

The Pizza pilot enables MariaDB strict mode for individual cell edits and row
changes, so malformed or out-of-range values are rejected rather than silently
coerced. The inline editor offers an explicit NULL action for nullable columns;
opening an existing NULL without editing it does not change the value. These
operations were tested against a disposable MariaDB instance.

`POST /v1/database/{bot}/rows/batch-delete` deletes up to 100 selected rows
from one InnoDB table in a single transaction. It checks the original values
of every row and rolls back if one is missing or changed. A timeout or lost
response can leave the commit outcome unknown, so refresh before retrying.
Database triggers may have nontransactional or external side effects.

The Pizza pilot file-action implementation also supports moving or renaming a
directory using `move_directory`. Moves are restricted beneath the bot's
working tree, refuse overwrites and reject symlink targets. The UI follows an
open file when its parent directory is moved and blocks the move while that
file has unsaved changes.

The file manager also supports copying folders, with a 50 MiB / 10,000-entry
limit. The operation stages the copy before publishing it and rejects symbolic
links, hard-linked files, mount crossings and changes observed during copying.
The newer uninstalled candidate preserves original ownership, ordinary modes,
POSIX ACLs and bounded `user.*` attributes, and rejects special permission
bits or visible unsupported attribute namespaces. It rejects a copy if the
agent cannot preserve metadata. Directories without owner read/write/execute
permissions are rejected. The agent also needs write access to the copied root
directory to publish it atomically; otherwise the copy fails before publication.
This is a file operation, not a consistent bot backup.

Single-file copies are limited to 10 MiB. They are staged before publication,
do not overwrite existing paths, and the newer candidate also preserves source
ownership, ordinary mode, POSIX access ACL and bounded `user.*` attributes.
Symbolic links, hard links, and source changes detected during a copy are
rejected. Earlier pilot versions did not preserve ownership or extended
attributes; verify the installed writer and its permissions before relying on
metadata preservation.

The historical original-Pizza pilot overview reports PHP socket reachability and the tail of the bot's
PHP error log where the agent has permission. A failed socket check is reported
as unknown because it can mean a permissions failure. For the first pilot, the
agent has explicit access to the test bot's PHP socket and its parent directory;
the PHP unit reapplies that ACL when the socket is recreated. Webhook delivery and
scheduler health remain unknown until the agent collects bot-level telemetry.
That historical endpoint did not start, stop, or reconcile services. The
separate `pizza-next` test zone now uses shared runtime and scheduler services
and reports bot-scoped observations; those observations are not proof of
delivery or customer migration readiness.
