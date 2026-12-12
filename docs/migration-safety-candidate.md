# Migration safety candidates

These components are uninstalled development candidates. They do not provide
a production zone change, complete bot backup, or automatic rollback. Tests use
disposable services and synthetic updates. The live pilot and customer bots have
not been migrated by these tests.

## Ownership and sessions

The optional D1 ownership table tracks an owner, a monotonically increasing
epoch and a handoff operation. Its conditional updates move from `active` to
`fencing`, then `fenced`, then either `active` on the target or `active` on the
original source after an abort. Starting and completing a handoff each advance
the epoch. A losing or stale operation cannot update the same record. An
operation ID remains on the final record to help inspect an uncertain response.

The table does not stop a bot or prove that either zone has acted. An isolated
batch candidate changes placement together with ownership after a signed target
claim; the separate ownership-only target activation path has been removed.
The target-ready proof now binds a canonical target hostname, package identity
and independent runtime-evidence digest. The batch rejects a hostname already
used by another bot, atomically updates the zone and bound metadata, and clears
the old source timestamp. Placement status remains `fenced`; a separate
verified activation must establish that the target is actually running. The
target metadata and runtime evidence still need trusted independent verification
and a real zone-key registry before this can be used for a complete migration.
With optional epoch enforcement enabled, the browser Worker now also refuses
sessions while placement status is fenced or unknown. A separate unconnected
target-running proof can mark that placement live only after a trusted zone key
and independent evidence verifier confirm the same bot, source, target,
operation and new ownership epoch. Repeating the same verified confirmation is
idempotent. This is a point-in-time claim, not continuous health or a complete
ownership fence. Legacy session mode does not enforce this barrier; migration
must not be enabled until epoch enforcement and its agent-side fence are active
and verified for every participating zone, and existing placement statuses are
independently validated. No production endpoint invokes the candidate.
The proof-bound helper selects the source key for a source-fence claim and the
target key for target claims. Both proof paths require a separate evidence
verifier and reject absent, negative or failed verification before mutation;
no trusted verifier or key registry has been integrated. No live endpoint invokes it. A
`source_runtime_stopped` attestation proves only the narrow stopped and drained
state recorded by the local candidate; it is deliberately rejected by the
complete source-fence transition.

CI exercises the batch against Wrangler's local Workers/D1 runtime, including
concurrent activation and an injected transaction failure. This does not
establish deployed D1 behavior or zone fencing. Cloudflare documents that
queries without the Sessions API go to the primary; any future use of read
replicas for ownership decisions must explicitly require a primary read. See
the [D1 database binding documentation](https://developers.cloudflare.com/d1/worker-api/d1-database/).

Optional epoch-bound sessions reject old epochs at the agent. The central
exchange can issue these only when explicitly configured and when the D1 owner
is active and agrees with the placement. Provision and verify both sides before
enabling this configuration. Removing the agent's epoch configuration can make
old, unexpired tokens usable again. The local epoch file is not a distributed
lease, and it does not stop PHP, cron, direct database clients or in-flight work.

The uninstalled central candidate also accepts `ENFORCE_ACCESS_EPOCH=selective`
with a JSON array of bot IDs in `ACCESS_EPOCH_BOTS`. Only listed bots receive
epoch-bound exchanges; they fail closed if the ownership row is missing,
fenced, inactive or disagrees with placement. Other bots keep legacy issuance.
Malformed, duplicate, empty and oversized rosters fail closed for all logins.
The roster is configuration, not a durable enrollment seal: removing an ID or
disabling enforcement can re-enable legacy issuance. Do not enable this until
the corresponding agents, central ownership records and a safe continuity path
for existing sessions are ready. The current agent epoch configuration applies
to every bot it serves, so all bots on a participating zone must be prepared.

An uninstalled agent candidate can preserve already-issued sessions while a
zone first enables epochs. A root-owned, bot-specific transition record binds
acceptance to one epoch and an eight-hour deadline. It accepts only existing
`zone` sessions with an original deadline inside that window; it does not
accept old central exchange grants. Refresh converts an accepted session to
the epoch format without extending its original deadline. A changed epoch,
closed access gate, revoked session or expired window denies the old token.
The gate and revocation store must be configured as well. A separate protected
enrollment seal makes a retry reuse the original deadline and refuses to
recreate a missing record; this helper is restricted to the two test bots.
This only covers enabling epochs on the same zone, not changing zones or
preserving a session after its original deadline. Direct privileged edits to
the records bypass the helper. Clock rollback and previously unseen exchanges
remain subject to the limitations in [session revocation](session-revocation.md).

A separate, disabled-by-default central relocation candidate accepts only a
still-valid epoch-bound token from the immediately preceding source zone. It
verifies that zone's signature and requires active D1 ownership and placement
on the target at the expected next epoch. The target receives a separately
signed relocation exchange, which it accepts only with its epoch, access gate
and revocation store configured; the original session deadline is retained.
Legacy tokens do not qualify. This does not independently prove that the
source was fenced or that the target imported the source cutoff. Do not enable
`ENABLE_SESSION_RELOCATION` until the complete coordinator and trusted
evidence establish those prerequisites. An unavailable target or incomplete
handoff returns an unavailable result rather than creating a session.

## Fencing and inboxes

The offline source coordinator records an operation-bound intent, denies owner
access, drains agent writes, advances the local session epoch, pauses inbox
intake and installs a persistent lifecycle restart fence. It keeps applied
fences on an error and does not provide an automatic release. Owner writes are
revalidated after obtaining their mutation lock. These controls assume the agent
actually uses the same configured roots. They do not stop external filesystem
or MariaDB writers and do not establish ownership of Telegram's queue.

The polling candidate requires a stopped bot, paused intake and a withdrawn
local webhook. It persists each returned update before requesting a later
offset. An abrupt exit or lost response leaves the already accepted updates in
the durable inbox; a later run may receive a duplicate. Limits apply to both
the number of polling iterations and the time between requests. The local API
call has its own socket timeout. An empty polling response is a point-in-time
observation, not a guarantee that more updates will not arrive. Telegram's
[getUpdates contract](https://core.telegram.org/bots/api#getupdates) and
[close contract](https://core.telegram.org/bots/api#close) must be accounted
for when designing the final local-server handoff. The
[Bot API documentation](https://core.telegram.org/bots/api#getting-updates)
also limits how long undelivered updates are retained, so a prolonged handoff
cannot be treated as an unlimited durable queue.

Telegram's [local Bot API server migration instructions](https://github.com/tdlib/telegram-bot-api#moving-a-bot-from-one-local-server-to-another)
specify withdrawing the webhook, closing the bot instance and moving that
bot's working-directory subdirectory before launching it on the new server.
The inbox snapshot and polling candidate do not transfer that directory.
Before a real cutover, verify its complete contents, exclusive ownership,
confidential transport, destination compatibility, closure uncertainty and
rollback against the exact Bot API builds. Never assume that observing an
empty polling response replaces this transfer.

Botsaz's current source derives this directory from the complete bot token,
so its name is a credential. On 2026-12-03, a read-only metadata check of the
authorized `8863203143` test bot found its state directory on Pizza owned by
UID/GID 101 with mode 0750, containing one regular mode-0600 file. Never put
the directory name in a transfer URL, archive entry, log or error message. The
target must determine its protected destination locally. This observation is
not a closed-instance snapshot or proof of recovery.

The separate offline Telegram-state snapshot candidate strips the token-named
parent from archive paths, rejects links and unexpected ownership, and binds
authentication to the bot and operation. Its caller must prove that the local
Bot API instance is closed and the source is immutable. Authentication also
requires the matching bot token at the target without including it in archive
paths or receipts. The archive can contain
credentials inside file contents: its HMAC provides integrity, not encryption.
An offline candidate can transfer it over pinned mutual TLS and verify the
matching token at the destination. The staged tree can be prepared for an
explicit non-root service UID/GID while its parent remains private. This does
not install the tree or prove that the source stayed closed. Certificate
provisioning and real-server compatibility remain open.

The offline transport encrypts inbox snapshots over mutually authenticated TLS,
pins both peer certificates and verifies an HMAC and snapshot integrity before
storing them. Its disposable-zone rehearsal uses loopback TCP; it does not
verify internet routing or public ingress. A repeated transfer ID with the same
snapshot can be retried after a lost receipt; a conflicting snapshot is rejected. The receiver stores an
inbox snapshot only. It does not activate a bot, transfer files or SQL, or
provide certificate provisioning, retention quotas or a network service.

The same-host rollback candidate requires stopped, drained, paused source and
target inboxes. It compares authenticated snapshots, preserves the old source
copy and leaves both sides fenced. Interrupted attempts must be reconciled
before another local transfer. This is not a cross-host ownership fence or a
rollback of a bot's working tree, database and external effects.

## Remaining release gates

Before a live test-bot handoff, the implementation still needs a trusted
central ownership and zone-key workflow, real Telegram local-server transfer,
external-writer fencing, coordinated full filesystem/Git/MariaDB backup and
restore, scheduler ownership transfer, and a tested recovery path at every
step. Rehearse the exact release on isolated infrastructure first, then verify
the placement and recovery path of each approved test bot immediately before
any cutover. Customer deployments remain outside the authorized test scope.
