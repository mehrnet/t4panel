# Agent contract v1

This page documents the earlier capability and reviewed-snapshot fixture. It
is not a complete description of the current direct-browser agent or the live
Pizza deployment. In particular, live worktrees and database mutations have
superseded the read-only snapshot assumptions below. See
[direct browser access](browser-access.md), [workspace operations](workspace-operations.md)
and [TODO](../TODO.md), and verify the installed agent before using an endpoint.

The API and agent exchange JSON objects with numeric `version` and string `kind` fields. Validate the envelope before dispatch. Version 1 accepts the following messages.

| Direction | Kind | Additional fields |
| --- | --- | --- |
| API to agent | `capabilities_request` | None |
| Agent to API | `capabilities` | `readOnly: true` |
| API to agent | `workspace_read` | `botId`, `view` (files or tables), `limit` (1–100), optional `cursor` |
| Agent to API | `workspace_page` | Up to 100 nonempty strings in `names`, optional `nextCursor` |
| Agent to API | `error` | `code` (unsupported_version, invalid_request, not_found, or unavailable) |

An absent next cursor means the listing has ended. Cursors are opaque URL-safe tokens. When serving requests, scope cursors to the bot and view and enforce the requested limit. File previews and table rows will get their own message shapes when implemented. Reject unknown fields and versions.

A valid message alone gives no access. The future transport must authenticate the API and verify its bot-scoped grant before any read. Both runtimes test the same [fixtures](../contracts/fixtures/agent-messages.json).

## Local capability service

Run `t4panel-agent serve` with `T4PANEL_AGENT_TOKEN` set to a randomly generated 64-character hexadecimal value. The default listener is `127.0.0.1:7310`. Set `T4PANEL_AGENT_LISTEN` to override the address or port. The service rejects non-loopback addresses.

Send `GET /v1/capabilities` with an `Authorization: Bearer …` header. Missing or invalid credentials return HTTP 401. The capability response uses contract v1. Workspace reads and per-bot grants are still pending.

## Read access grants

For the isolated pilot rehearsal, set `T4PANEL_AGENT_ZONE` and
`T4PANEL_AGENT_GRANT_KEY` together on the agent. Use a unique random
32-byte key per zone and encode it as 64 hexadecimal characters. On the API,
`T4PANEL_AGENT_ROUTES` maps a zone ID to an HTTPS `endpoint` and the matching
hex `key`. Keep these values server-side.

After verifying the owner and current placement, the API signs a 30-second
HMAC-SHA256 bearer grant scoped to one bot, zone, and read view. The API rejects
redirects and applies a two-second request deadline. The agent checks the
signature, expiry, scope, and pilot bot allowlist on
`GET /v1/read-access/{bot}/{view}`. HTTP 204 confirms authorization only.
The API returns 503 when a configured agent route fails the check.

The agent continues to bind loopback. A pilot host needs a private,
certificate-verified HTTPS route from the API to that listener. File and
database handlers are still pending. The capability and workspace metadata
rehearsal can run without enabling agent routes.

## File listing and previews

Set `T4PANEL_AGENT_FILE_ROOT` to a trusted, operator-prepared tree to enable
the file routes on Linux. For each bot, put a `manifest.json` under its bot ID
directory. The manifest maps relative source paths to `shared` or `private`.
Place the selected files under the matching origin directory. Each manifest
contains the effective view, so an override appears once with private origin.

`GET /v1/files/{bot}` lists up to 100 entries. A
`GET /v1/files/{bot}/{path}` call returns an allowlisted UTF-8 source preview
up to 64 KiB. Both require a valid files grant for the bot and zone. The agent
opens files relative to a retained directory descriptor, with kernel-enforced
constraints against symlink traversal and mount crossings. Hidden paths and
common credential filenames are rejected. The manifest publisher must review
source for embedded secrets and keep generated config and runtime files out
of the tree.


Run the API workspace's `publish-files` command with the approved bot ID,
Botsaz state root, deployment JSON path, review JSON path, and existing export
root. The review is an array of `{path, origin, sha256}` entries. Review the
actual bytes and select the effective origin for each path. This initial
publisher reads paths relative to the recorded release or instance directory.
Use a trusted state snapshot and a service-controlled export root. A digest
mismatch aborts publication. Give the agent's group read access to the export.
Publish to a fresh export root for replacement snapshots, then restart the
agent with the new root.

With agent routes configured, the owner API returns the file listing from
`/t4panel/filemanager?botId=…`. Add `path=…` to request a preview. The API
rechecks authorization and placement before returning the agent response.

## Database browsing

Set `T4PANEL_AGENT_DATABASES` in the agent's protected environment file.
The JSON object maps an approved bot ID to an array containing its absolute
MariaDB socket path, schema name, username, and password, in that order.
Provision a dedicated MariaDB account per bot with SELECT on its schema.
Keep the credential on the zone. Use a local socket accessible to the agent.

`GET /v1/database/{bot}` requires a database read grant for that bot and zone.
It lists base tables in name order. Add `table` to read rows and receive column
names. Row browsing requires a primary key and orders by that key. A table
without a primary key, with unsupported identifiers, or with more than 16
columns returns HTTP 422. Cells are text previews truncated to 64 characters.
SQL NULL stays JSON null. Use `limit` (1–25) and `offset` (0–10000).
`nextOffset: null` marks the end of the browse window.

The agent runs structured reads with a two-second deadline and at most four
concurrent database requests. Live account provisioning is tracked separately.

The database agent reports exact table and row totals. Database writes are
read-only by default and opt in through either the existing single-bot
`T4PANEL_AGENT_DATABASE_EDIT_BOT` setting or a JSON array in
`T4PANEL_AGENT_DATABASE_EDIT_BOTS`. The list is limited to 2,048 unique valid
bot IDs and each ID must have a configured database binding; specifying both
settings or an invalid list prevents the candidate agent from starting. The
environment configuration is read on startup and is not yet managed by
provisioning. Alternatively, the uninstalled agent candidate supports
`T4PANEL_AGENT_DATABASE_REGISTRY`, a path to a root-owned, mode-0640 file in a
protected root-owned directory readable by the agent. Its JSON has `schema: 1`
and a `bindings` array, each with `botId`, absolute `socket`, `database`,
`username`, `password`, and Boolean `writable`. The file is limited to 2 MiB
and 2,048 entries. Duplicate bots, accounts or schemas, symlinks, hardlinks,
unsafe permissions, malformed documents, and conflicting environment settings
are rejected. This option requires `T4PANEL_AGENT_MUTATION_FENCE_ROOT` and
`T4PANEL_AGENT_MUTATION_FENCE_SEALS=1`.
Replace the complete file atomically with a correctly owned and permissioned
file in the same directory; the agent checks it on each request and caches
unchanged snapshots. An invalid replacement fails closed, including for peers.
Do not expose or log this file's credentials.

For a new isolated installation, root may run
`provision-database-registry.py --group t4panel-agent` to create the dedicated
`/etc/t4panel-agent/database-registry/` directory, empty registry and lock.
It requires the parent directory and group to exist, refuses an existing
directory (including partial state), and does not change agent settings or
start a service. Set the registry environment variable to that directory's
`databases.json` only after independently preparing the bot fences and database
grants. An [example agent drop-in](../deploy/t4panel-agent-database-registry.conf.example)
sets the required registry and sealed-fence paths; it is not installed by
provisioning. Remove conflicting static database settings before enabling it.
An interrupted or missing installation requires inspection and
recovery; do not recreate it as an empty registry for an existing zone.

A registry writer must acquire the affected bots' exclusive mutation fences
before changing bindings or write permissions and hold them until the atomic
replacement is complete. Agent writes take the corresponding shared fence and
revalidate their snapshot after acquisition. This coordinates cooperating
writers and in-flight agent writes only; it does not stop independent database
clients, revoke their credentials, or establish a real ownership handoff.
Provisioning must separately verify socket identity, database grants and
recovery before registering a tenant. The uninstalled root-only
`t4panel_database_registry_writer.py BOT_ID` candidate accepts an `expected`
binding and a `replacement` binding as a JSON object on standard input, with
null meaning absent or removed. It refuses stale edits, restricts the target to
the two approved test bots, takes the bot fence and a pre-existing root-owned
mode-0600 `.databases.lock`, verifies its protected device/inode identity,
validates the entire registry, and syncs an atomic
replacement. It emits only the bot ID and whether the file changed. Protect
the lock and its `.databases.lock-identity` file from replacement; a missing
or mismatched identity fails closed. Copying these files to another filesystem
does not recreate their identity and requires a separately reviewed offline
recovery. This identity is separate from the per-bot mutation lock seals.
The registry writer also requires a protected per-bot `.seal` matching the
mutation lock's device and inode. For a fresh pilot lock, root may use
`provision-mutation-fence.py BOT_ID --sealed`; an existing unsealed lock is
not silently sealed. An isolated pilot may explicitly adopt an existing lock
with `adopt-mutation-fence.py BOT_ID --expected-device DEVICE --expected-inode INODE`
after independently establishing that identity. Adoption takes the lock
exclusively and rejects a conflicting or incomplete seal; it does not establish
that the supplied identity is trustworthy, that every writer takes the lock,
or that PHP and cron have drained. A failed operation may leave a partial seal
which must be inspected offline rather than overwritten. The agent checks the
same seal after taking its lock and
fails closed if either file is missing, unsafe or replaced. Preserve both
files and inspect interrupted or moved state offline. Other agent configurations
retain the legacy unsealed behavior unless the seal option is enabled.
The seal option applies to every bot mutation handled by that agent, not only
database requests. Enabling it with an unsealed bot blocks that bot's writes;
prepare and verify every affected bot before any shared-agent rollout. Reads
do not take this mutation lock.
Protect the input and never pass credentials in command arguments. No production
provisioning or live rollout is implemented yet. Each write still requires that bot's owner browser
session, its mutation fence when enabled, and the relevant database grants.
Inline edits require an account with
`UPDATE` on that bot’s permitted columns. The
pilot supports short text cells in tables with a single integer primary key.
The update compares the previous cell value atomically and returns HTTP 409
when it has changed.

## Runtime status

`GET /v1/php/{bot}/runtime` returns lifecycle state, PHP socket reachability,
scheduler status, webhook status, and a bounded tail of the bot's readable
`error_log`. `PUT /v1/php/{bot}/lifecycle` accepts `{"action":"start"}` or
`{"action":"stop"}` for an owner session on the two approved test bots; all
other IDs are rejected by the agent and root bridge. See the [lifecycle
contract](bot-lifecycle.md). The bot ID is validated and used to select
`/run/t4panel-{bot}/web.sock` and
`/run/t4panel-scheduler/{bot}.json`; scheduler reports are shown only when
their embedded bot ID matches the request and their timestamp is no more than
10 seconds old. Missing or stale data is reported as `unknown`. Webhook health
remains `unknown`; scheduler status includes attempts, outcomes, overlap and
capacity skips, and interrupted-run counters. The lifecycle route controls do not call Telegram
`deleteWebhook` or verify pending-update behavior. The multi-tenant scheduler
candidate can report every bot in its root-owned roster, but it is not installed
on Pizza and no live scheduler data has been verified there. See the
[scheduler candidate](shared-scheduler-pilot.md).

Newer reports include `botId`. The workspace accepts older responses without
it but rejects a present ID that does not match the requested bot. Older
reports without lifecycle data display an unknown state with controls disabled. It bounds
the response and validates health, lifecycle, timestamps and counters before
displaying them. Malformed or unavailable responses do not enable controls.
This validation does not establish that a reported process is healthy or that
delivery and pending-update state have been drained.

An opt-in observation socket can add `webhook.urlState` (`matching`, `other`,
or `absent`), `pendingUpdates` and `observedAt` to an approved test bot's owner
session report. These describe one local Bot API response at the recorded time;
a matching URL does not establish delivery, ownership, or a drained queue.
Read grants do not receive these fields. The separate socket checks the agent
peer, permits only the two test bots and performs only `getWebhookInfo`. It
never returns a URL or token. The agent permits at most one observation per
test bot at a time, with two total. Missing, busy, fenced, timed-out, or invalid
observations remain `unknown`. The socket and protected bot configuration are
not installed by the agent package and have not been activated on Pizza.

Runtime status also reports `scheduler.enabled` from the root-owned scheduler
roster (`true`, `false`, or `null` when the roster is missing or invalid).
`PUT /v1/php/{bot}/scheduler` accepts `{"enabled":true}` or `false` only from
that bot's owner session. The root bridge accepts only the two approved test
bot IDs. Enabling requires a running lifecycle state, a valid selected PHP pool
and cron entrypoint, and an active shared scheduler. Roster changes are locked,
schema-checked, and atomically replaced. The scheduler reloads the roster and
acknowledges the desired state; `pendingDrain` means an already-running cron is
finishing, and `applied` reports whether the shared scheduler observed the
change. No running cron is killed to disable future runs.

This bot-scoped status behavior passed the full CI workflow in
[run 46371392175](https://github.com/mehrnet/t4panel/actions/runs/46371392175),
including the agent build, Rust tests and artifact verification.
