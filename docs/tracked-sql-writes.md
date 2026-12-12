# Tracked SQL writes

## Two-bot test zone

The journal is active on `pizza-next` for the two authorized test bots as of
2026-12-12. [Isolated rehearsal 48970452160](https://github.com/mehrnet/t4panel/actions/runs/48970452160)
used the exact installed `428c1e4` agent with disposable MariaDB: a timed-out
write retained its mutation fence until completion, the switch rolled back
before exposing tracked writes, and completed results survived a restart.
The test-zone rollout held both bots' cooperating mutation and lifecycle locks,
kept the scheduler, webhook receiver and router running, and preserved existing
sessions. Public owner access and cross-bot denial passed afterwards; both bots
reported reachable PHP, active schedules, matching webhooks and zero pending
updates. Each bot completed one tracked zero-row update; submitting its same
operation ID again returned the saved result.

The live journal is `/var/lib/t4panel-agent/write-journal`; its drop-in is
`/etc/systemd/system/t4panel-agent.service.d/write-journal.conf`. The private
rollout record and the test operation IDs are under
`/root/t4panel-artifacts/journal-enable-428c1e4`. Preserve these files, the
session-revocation state and a compatible configured agent during any restart,
upgrade or recovery. Never disable the journal, reset its marker or discard
records to create capacity. Previous test-bot backups predate this state.
The 512-operation per-bot limit remains in force without automatic retention;
when reached, new tracked writes are rejected. The later stopped test-bot
backups include the retained journal; continuous backup and cross-zone
transfer are still open. No customer zone was changed.

The deployed database workspace shows the number of retained operations and
the limit last reported by the selected bot's zone. It refreshes after a
tracked-write attempt, when the window regains focus and once a minute while
visible; an owner can also click it to refresh. Near the limit it warns that
new tracked writes will stop at capacity. The history endpoint is an
observation of filenames and can race other writes, so this is not an atomic
reservation or a guarantee of available space. The agent remains authoritative.

The opt-in agent candidate accepts confirmed `INSERT`, `UPDATE` and `DELETE`
queries at `POST /v1/database/{botId}/writes`, optimistic inline cell edits
at `POST /v1/database/{botId}/writes/cell`, confirmed single-row changes at
`POST /v1/database/{botId}/writes/row`, confirmed batch deletes at
`POST /v1/database/{botId}/writes/batch-delete`, and confirmed single-table
imports at `POST /v1/database/{botId}/writes/table-import`. The browser generates a random
32-character lowercase hexadecimal operation ID before submitting. The agent
reserves that ID durably in its private journal before executing the statement.
It returns a bot-scoped record and accepts status requests at
`GET /v1/database/{botId}/writes/{operationId}`. A duplicate with the same ID
and statement returns the existing record without executing again. Reusing the
ID with a different statement, cell edit, selected rows, or operation type returns a conflict.
The journal stores a SHA-256 digest, not the statement, cell values or database
credentials. An edit's digest covers its typed table, column, key, expected
value and replacement value. A single-row digest includes its action, table
and values. A batch digest includes the table and all selected
row values; its explicit confirmation is checked before reserving an ID. An
import digest includes the table and exact export content without storing them.

`completed` means the database client received a successful commit response and
the affected-row count was recorded. `unconfirmed` means the operation may
still be running or its outcome may be unknown after an interruption;
`indeterminate` means the attempt ended without a confirmed commit response.
Neither state permits assuming a rollback or automatically re-executing the
statement. Inspect the database and application side effects before choosing a
new operation ID. A crash can happen after the database commits and before its
result is recorded. A successful response also does not prove that external
trigger side effects were reversible or successful.

A completed cell edit with zero affected rows means the database reported no
changed row; it does not prove that no trigger ran. Refresh and inspect the
data before making another edit. An unresolved cell remains read-only in the
editor, which can check its operation or close and refresh; a refresh alone
does not prove an unconfirmed operation has finished.
Tracked batch deletion uses the existing InnoDB transaction and stale-row
checks. A database error or lost commit response remains indeterminate; inspect
the rows and trigger side effects before retrying. Rows selected across pages
remain part of one request.

API clients can discover `rowAvailable` in the capabilities response, then
submit `{ "operationId": "…", "confirmWrite": true, "change": { "action":
"insert" | "delete", "table": "…", "values": { "column": "value" } } }`.
Column values are strings or null. Deletes require the complete previously
observed row, including its non-null primary key. The tracked operation only
attempts base tables using InnoDB and holds a table metadata lock while
checking the engine and writing. An error is recorded as indeterminate;
inspect the row and any triggers before deciding what to do. Triggers may
modify nontransactional tables or external systems, so an InnoDB table alone
does not guarantee that all side effects can be rolled back. This API does not
restore the removed Add row control in the workspace.

A tracked import retains the existing preview, integrity and table-schema
checks. A completed record counts rows after the import transaction received a
successful commit response. An unconfirmed or indeterminate import must not be
retried blindly: check its operation ID and inspect both the table and any
trigger side effects. Older agents fall back to an explicitly confirmed
untracked import; if capability discovery is unavailable the browser blocks
the import until it can check. The ID is saved locally, not the uploaded SQL.
Both import endpoints authenticate the bot session before reading request
bodies. They share four concurrent upload slots, with at most one upload per
bot, and a 60-second request deadline including body reading. Status checks use a
separate pool. A timeout does not prove that an accepted import stopped.

The workspace saves up to 512 operation IDs per bot in local storage and
keeps them available for manual recovery. It does not store SQL or tokens there.
If local storage is unavailable, copy the displayed ID before leaving the
page. A missing record or unavailable zone does not prove that a write did not
run. A different browser can discover IDs on the original journal; another
zone needs access to that original journal to recover the record. The workspace checks capabilities
before writes: older agents use the existing untracked query or cell endpoint.
An unavailable capability check requires an explicit untracked selection for
queries and blocks cell edits or batch deletes until capability can be checked.

An owner session can explicitly list up to 512 operation IDs currently visible
in its bot's journal via `GET /v1/database/{botId}/writes/history` and check
each result independently. This listing contains no SQL, row values or digests;
it is sorted by ID, not time. It is an observation of filenames, not a complete
or atomic history: concurrent writes, incomplete or lost journal state, and
zone changes can omit records. An absent ID never establishes that an operation
did not run. An unsafe directory or malformed matching filename makes the list
unavailable. The listing has one dedicated permit so directory scans cannot
occupy the result-check pool. It currently scans the shared journal directory;
its cost and file layout require further capacity work before production rollout.

## Installation and boundaries

The feature is off unless `T4PANEL_AGENT_WRITE_JOURNAL` names an existing,
canonical, mode-0700 directory owned by the agent identity. It must contain
an agent-owned mode-0600 `.initialized` file whose exact content is
`t4panel-write-journal-v1` followed by a newline. A missing, altered or unsafe
marker prevents startup and journal access. The example systemd drop-in only
creates the directory; it deliberately does not initialize a missing marker.
On a verified fresh isolated zone, with the agent stopped and an existing empty
mode-0700 directory owned by the `t4panel-agent` identity, root can run
`provision-write-journal.py --fresh-offline-zone`. The helper checks systemd,
refuses any existing directory content, and syncs a protected lock and marker.
It is a first-install operation, not a recovery command. Never recreate the
marker over a lost or restored journal: recover the
original journal and investigate possible writes first. This marker cannot
detect every partial loss of journal files. A complete provisioning and
cross-zone recovery protocol remains necessary. Before installing it on any
additional zone, rehearse the exact artifact and rollback on isolated
infrastructure. One agent process holds an exclusive journal lock. Each
bot has a hard limit of 512 retained operations; reaching it rejects new tracked
writes instead of deleting evidence and making an old ID executable again.
Automatic retention, archival, capacity administration and coordinated live
cross-zone journal transfer are not implemented. Keep the journal intact across agent restart,
backup, zone migration and rollback; a restored or lost journal cannot prove
that earlier IDs have not executed. This bounded file-based pilot has not been
capacity-tested for production tenants.

Write requests must acquire one of the shared database permits before queuing
blocking work. Journal reads have a separate, bounded permit pool, so an owner
can check results when the database write pool is full. A busy response does
not by itself prove that an earlier request with the same ID did not start.
The agent caches up to 2,048 bot quota counts in memory under the journal's
existing serialization lock. It rescans a bot after an unexpected directory
metadata change or failed journal mutation; the first reservation after restart
still scans the shared directory. This is a performance optimization, not a
proof against lost records or a replacement for exclusive journal ownership.

The journal covers tracked SQL queries, inline cell edits, single-row changes, batch deletes and table imports
submitted through the new endpoints. Existing query, inline-cell, row, batch-delete and table-import
endpoints do not gain tracked outcomes from it. Existing database permissions, bot session checks and the
optional mutation fence still apply. The fence is held through execution when
configured. Full bot-wide write fencing, durable operations for the other
endpoints, data recovery and the consumer migration remain separate work.

## Live observation candidate

An uninstalled, root-only test-bot candidate can authenticate a point-in-time
snapshot of one bot's retained records while the shared agent remains running.
It pins the agent executable and journal lock, holds the selected bot's sealed
mutation lock, and checks the journal again before and after publication. Its
HMAC binds the bot, zone, snapshot ID and records; it does not encrypt them.
The [isolated real-agent rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48974094466)
tested peer writes, unconfirmed outcomes, tampering, agent restart and a
failure after linking the file. Its command also passed the later
[focused rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48974368198);
the standalone observation has not been used on the live zone.

A snapshot is evidence of the journal at that instant only. It does not
include the working tree, database, Telegram state or session state; it does
not fence PHP, cron, direct database writers or future mutations. Never restore
it over a newer journal or infer that a missing operation did not execute. A
failed or interrupted capture can leave a linked snapshot or temporary file;
quarantine it for operator inspection even if its HMAC verifies. A successful
authentication alone does not prove that capture returned successfully or that
the source was complete. This candidate does not provide retention or authorize
a migration.

## Offline transfer candidate

The uninstalled root-only `write-journal-transfer.py` candidate exports and
imports one approved test bot's retained records. It requires the agent's
exclusive journal lock to be free, both known `t4panel-agent` and `t8panel-agent`
systemd units to report stopped or absent, an initialized target journal, and
a root-owned private snapshot and key. Its HMAC binds the bot, source and
target zone names, ownership epoch, transfer operation and exact records. It
does not encrypt the snapshot or authenticate the zones independently.

The importer rejects conflicting IDs and over-capacity merges. It durably
records an incomplete import before publishing records; the candidate agent
refuses to open a journal with that marker until the same authenticated import
is resumed. Older agent binaries and agents started without this journal
configured do not recognize that marker, so they must also be prevented from
starting until the import is complete. The service check is a point-in-time
observation and cannot find unmanaged agents or prevent a later start. The
helper does not stop an agent and cannot establish that the
source remains fenced, that a snapshot is the latest one, or that PHP, cron,
database writers and Telegram updates have drained. A restored or old snapshot
cannot prove that later operation IDs never ran. Keep both bots fenced and
establish source ownership and recovery separately. This whole-agent offline
procedure is not suitable for Pizza's shared production service.

Full [CI run 47805512999](https://github.com/mehrnet/t4panel/actions/runs/47805512999)
passed for `05c0c2fc36c5aab03edf221ffe0d8b9ecfc85a7e`. It tested the
packaged agent against disposable MariaDB, duplicate submissions, disconnects,
agent interruption, capacity limits, bot authorization and browser recovery.
The first-install helper also passed a disposable Debian 12/systemd 252 test.
All six downloaded artifacts passed their SHA-256 checks; this is not a live
installation or a production rollout.
