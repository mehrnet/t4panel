# Offline backup and write-journal recovery set

## Prepared recovery workspace

The uninstalled `prepare-workspace` command authenticates a recovery set with
its inbox and creates one private workspace containing the restored worktree,
SQL snapshot, inbox snapshot and authenticated write journal. Its receipt
binds these components to the same bot and transfer. `verify-workspace`
rechecks the original set and all prepared content. Repeating preparation of
an intact published workspace is read-only and idempotent. A complete staged
workspace is reverified and can be published on retry. Incomplete private
staging is retained and blocks another preparation for that operation; inspect
it rather than deleting or reusing it automatically.
`inspect-workspace` reports absent, interrupted, fully staged, published or
conflicting state without modifying it. A staged or published result is
reverified against the original authenticated set before it is reported.

The command does not import SQL, replace an active journal or inbox, transfer
Telegram local-server state, start services or establish source freshness.
Its result explicitly reports `safeToActivate: false`. Use a separate,
verified target and durable fences before applying any component. The tool
and its interruption checks require an isolated CI rehearsal before deployment.
For version-2 backups the manifest also retains source ownership and extended
attributes, but this preparation step does not apply or map them to the target.
The result reports `filesystemMetadataRecorded` and `metadataApplied` so
callers can distinguish older backups from a recorded, still-unapplied inventory.

## Experimental identity mapping

`plan-workspace-identities` authenticates a version-2 recovery set and checks
an operator-supplied root-owned mode-0600 mapping file in a private directory.
The JSON document has the shape `{"schema":1,"users":{"SOURCE_UID":TARGET_UID},
"groups":{"SOURCE_GID":TARGET_GID}}`, where keys are canonical decimal
strings and targets are existing non-root numeric IDs. It requires a mapping
for every source owner, group and named POSIX ACL principal. Distinct source
IDs remain distinct by default. An explicit `"allowOwnerMerge":true` permits
multiple legacy owners or groups to map to one target. A named access ACL
entry involved in a merge is removed only when it is redundant for the source
owner or has the same effective permissions as the mapped owner or group;
other merged access entries and all merged named default entries are rejected.
Consolidation can still change which people or processes share an identity, so
the operator must review the entire source tree and target access policy.
The planner validates access and default ACLs,
rejects special mode bits, symlink attributes and unsupported security or
system attributes, and allows bounded `user.*` attributes. Version-1 backups
do not have enough metadata for this mapping.

This command reports only a validated plan; it neither changes a file nor
checks that the destination accounts belong to the intended bot. The operator
must establish the correct target identities and isolation separately. Applying
the plan does not establish safe activation.

`prepare-mapped-workspace` makes a separate, root-protected copy of the
authenticated worktree, SQL snapshot, update inbox and write outcomes, applies
the validated ownership and ACL mapping, and verifies the resulting set. It binds the
source receipt, manifest and mapping into a new authenticated receipt. The
original recovery set and prepared workspace remain untouched. Repeating an
intact completed operation is read-only; a fully sealed stage can be verified
and published after an interruption. Partial stages are left private and must
be inspected with `inspect-mapped-workspace`. `verify-mapped-workspace` reauthenticates the source and checks
contents, owners, modes, timestamps and supported attributes.
Fresh identity mapping requires effective `CAP_CHOWN`, `CAP_DAC_OVERRIDE` and
`CAP_FOWNER`: ownership is changed before modes, ACLs and timestamps are
restored. The helper checks these capabilities before creating a mapping stage.
They do not prove that the filesystem or an enclosing sandbox permits the
operation; keep any failed stage private and inspect it before retrying.

The mapped copy has no live effect: its parent remains root-only, SQL is not
imported, and Telegram state, journal and inbox are not applied by this
command. The mapping is an operator assertion, not proof that the target IDs
belong to this tenant. Verify target accounts, isolation, source freshness and
all durable fences before any independent deployment or activation.

`check-mapped-target` adds a read-only, point-in-time check of the target's
existing `t4b<botId>` account and dedicated group. It rejects root or aliased
IDs, shared tenant groups, unexpected supplementary groups, non-tenant file
owners and mappings to unrelated accounts. Named ACL principals may refer to
the dedicated tenant or the established t4panel agent and router identities.
It does not create accounts or check which PHP pool, scheduler, agent or
Telegram server is actually running. Account state can change after the check;
its result still reports `safeToActivate: false`.

## Private package including Telegram state

The uninstalled `prepare-complete-workspace` candidate makes a separate
root-only package containing the authenticated source recovery set, a mapped
worktree with SQL, inbox and write outcomes, and a separately authenticated
local Bot API state archive. The package receipt binds both components to the
bot, operation, source zone, destination zone and epoch. The token is read from
the protected webhook configuration, not passed on the command line or stored
in the package receipt. `verify-complete-workspace` verifies all components
without the original source copies. It still needs the transfer key, matching
webhook token and destination identity mappings.
`check-complete-target` additionally observes the dedicated tenant account
and allowed ACL principals in that verified package. It does not attest the
running PHP pool, scheduler, agent or local Bot API, and the observation can
become stale.

Publication does not overwrite an existing package. `inspect-complete-workspace`
reports absent, interrupted, sealed and published states without activation.
A sealed interrupted stage can be verified and resumed; other partial stages
remain private for operator inspection. When using separate inputs, capture the
source set and Telegram archive under appropriate fences. This packaging step does not prove that they were
captured at a consistent point, that the local API was closed, or that all
writers were drained. It never imports SQL, installs Telegram state, starts a
bot or authorizes activation. It is limited to the two approved test bots.

## Experimental capture with an update inbox

The uninstalled `capture-coordinated-complete` candidate additionally captures
the local Bot API state while the same cooperating lifecycle, scheduler, agent,
intake and dispatcher locks remain held. It checks the matching recorded
webhook withdrawal and Bot API closure before and after the archive capture,
and publishes one authenticated private set. `verify-coordinated-complete`
checks that set; `prepare-from-closed` produces a mapped private target package.
When the source agent uses session revocation, the caller must provide the
session state and seal roots. The agent must advertise the access-fence
recheck; a legacy capture then fails closed. The authenticated set and prepared
target package include the bot-scoped cutoff and issued-time watermark.
`apply-session-from-complete` merges that state into an enrolled target only
while its access is denied and the pinned target agent enforces the same
fence. The merge retains the stricter value and can be retried. Legacy sets
report `sessionStateIncluded: false`; they do not supply this protection.
The supported gate command and session import serialize with the bot's
lifecycle control lock; the gate command also refuses to reopen a source with
a migration intent or fence. A privileged process that directly edits the
gate or bypasses the cooperating controls is outside this guarantee.
The focused [capture and restore rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48951416672)
used synthetic data and a disposable agent, including tampering, retry and
interrupted preparation. It does not activate either zone or migrate sessions.
The capture does not contact Telegram, prove the historical closure journal is
correct, exclude other local API callers or direct writers, or authorize a
target to start. It is limited to the approved test bots and remains uninstalled.

`send-closed-complete` and `receive-closed-complete` transfer the coordinated
set over mutually authenticated TLS with pinned peers. The receiver verifies
the operation-bound outer receipt, the recovery data and the Telegram archive
before publishing a root-only copy. Retries reuse only an identical verified
set; incomplete receive stages are bounded and cleaned for that bot and
operation. The transfer key and protected webhook configuration must already
exist on both zones. Transfer does not establish exclusive Telegram ownership
or start the target.

A GitHub Actions rehearsal transfers a synthetic offline set between two
resource-limited containers with separate filesystems and MariaDB servers,
interrupts the first connection, and checks private target restoration. This
is not a real Telegram ownership transfer or a production source-drain test.

`capture-with-inbox` extends the coordinated test-bot capture with a snapshot
of its durable update inbox. It holds the bot's dispatch and intake locks
alongside the lifecycle, PHP/scheduler and agent mutation locks until it
publishes one private directory. That directory contains the recovery pair,
the SQLite inbox with queued, uncertain and completed-update records, and an
authenticated receipt binding both components to the bot, zones, epoch and
operation. `verify-with-inbox` checks the receipt and both components without
printing update contents or authorizing activation.

The set is stored unencrypted. `send-with-inbox` and `receive-with-inbox`
transfer the complete set over certificate-pinned mutual TLS. The receiver
authenticates every component and syncs its private staging directory before
publishing it and acknowledging storage. A retry of the same authenticated
set is idempotent; different content for the same operation is rejected.
Interrupted staging is cleaned only for that bot and operation. Neither
transfer nor verification restores the components or starts a bot. The set
does not include the local Telegram Bot API state or prove that Telegram,
legacy workers, direct writers or detached processes have drained. A capture
therefore reports `telegramStateIncluded: false`, `sourceComplete: false` and
`safeToActivate: false`. If publication becomes uncertain, preserve the
private output and all source fences for inspection.

Focused [CI run 48050550988](https://github.com/mehrnet/t4panel/actions/runs/48050550988)
passed for `28461c6` with real agent and disposable MariaDB, queued and
uncertain synthetic updates, a retained completion receipt, dispatcher
contention, interrupted snapshot, tampering and an unaffected peer. It also
ran both commands through protected system paths. This candidate is not
installed on Pizza and the rehearsal did not contact Telegram.

Focused [CI run 48052497765](https://github.com/mehrnet/t4panel/actions/runs/48052497765)
passed for `ea8bf5b`: it exercised pinned certificates, wrong identities,
tampering, partial transfers, four abrupt receiver exits, lost acknowledgments,
safe retries and peer staging. The one-shot command fixture also checked
private credentials and hostname verification. This used synthetic data on an
isolated runner, not an actual zone or Telegram. The focused
[run 48052632830](https://github.com/mehrnet/t4panel/actions/runs/48052632830)
also transferred a set created by the real agent and disposable MariaDB.

## Experimental runtime-coordinated capture

The uninstalled `capture-coordinated` command adds the existing source
migration intent and local runtime controls to `capture-live`. While taking
the backup and journal, it holds the selected bot's lifecycle, scheduler/PHP,
intake and agent mutation locks. It checks the stopped and draining state,
withdrawn route, operation-bound intent and persistent fence, paused intake,
access gate and epoch. The agent must be the pinned, unprivileged process and
must be configured to use those same access and mutation roots. Lock and fence
identities are checked again before and after publication. If the last check
fails, a private published set may remain and must be inspected; it is not
authorized for activation.

Run the command only from an isolated checkout or from a directory containing
both the runtime-config and offline-backup archives; it needs the protected
router inventory and an already prepared, stopped source. Its output reports
`localFencesHeldDuringCapture` and still reports `sourceComplete: false` and
`safeToActivate: false`. The locks cover cooperating components only. They do
not establish that legacy workers, detached PHP, direct filesystem or database
clients, other agents, or Telegram are stopped or drained. The operator must
independently verify the running agent's digest and all external writers.

In [focused CI run 48047331102](https://github.com/mehrnet/t4panel/actions/runs/48047331102),
candidate `1dc842f` captured a synthetic stopped bot with a real agent, systemd
and disposable MariaDB while a peer write completed. It rejected stale
operation identity, a busy cron lock, a differently configured access gate
and a removed gate during capture. No live bot or Telegram service was used.
[Run 48048394326](https://github.com/mehrnet/t4panel/actions/runs/48048394326)
also rejected a replaced scheduler lock and invoked the command against the
protected system-path fixture; it did not exercise public routing.

## Experimental bot-fenced capture

The uninstalled `capture-live` variant is limited to the two approved test
bots. It keeps a compatible shared agent running while taking an exclusive,
sealed mutation lock for one bot. It checks the systemd invocation, process
start, unprivileged agent identity, operator-supplied executable SHA-256,
journal and fence paths, configured seal enforcement, and the agent's actual
kernel-held journal lock before and during capture. Other bots may continue
using the agent. The selected bot's cooperating agent writes are blocked until
the lock is released. The opened fence directory and its trusted ancestry are
rechecked before publication; changing that directory aborts capture.

Focused [CI run 48045479576](https://github.com/mehrnet/t4panel/actions/runs/48045479576)
on `58d5114` also exercised a real in-flight MariaDB write and replaced the
fence directory during capture. Capture rejected both without publishing a set;
the write then completed. These are isolated synthetic fixtures.

The operator must independently verify that the pinned executable is an
approved build that enforces those fences. The hash is an operator assertion,
not an attestation of the source or of all writers. This does not fence PHP,
cron, direct filesystem or database clients, older/unmanaged agents, or
Telegram. It neither proves source freshness nor authorizes activation. Do
not use it on Pizza until the exact services, writer inventory and independent
source fences have been verified on an isolated zone. On an unexpected process
change or crash after publication, keep the resulting private output and all
fences for inspection; do not activate from an ambiguous capture.

## Offline capture and transfer

This is an uninstalled, test-bot-only candidate. It couples an authenticated
whole-bot backup to a retained SQL-write journal snapshot. Both must come from
the same already-fenced source; neither the helper nor its receipt proves that
the source was drained, that snapshots are contemporaneous, or that a target
may start. Do not stop Pizza's shared agent to use it.

The pair receipt authenticates the backup tag and exact journal bytes together
with the bot, source and target zones, ownership epoch and transfer operation.
It uses the same protected, shared 32–64 byte key as the existing backup and
journal transfer. It is not an independent zone signature. Pinned mutual TLS
encrypts transport; stored files remain unencrypted and must stay in root-only
directories. No credentials or journal records are printed by the command.

The optional `capture` command creates a backup, journal snapshot and pair
receipt together, holding the agent's exclusive journal lock throughout the
database dump and publication. It checks the journal again before publication;
it does not fence direct writers or prove that prior SQL work has drained.
It requires the known agent services to be stopped and must not be used by
stopping Pizza's shared agent. `verify-capture` reauthenticates the saved source
set; `send --capture-dir` checks and transfers that same set without silently
re-pairing different components. An abrupt capture-process exit may leave a
private `.capture-recovery-*` staging directory for operator inspection.

After preparing a capture, or separately preparing a whole-bot bundle and an
offline journal snapshot,
run `python3 scripts/transfer-recovery-pair.py receive --help` on the target and
`python3 scripts/transfer-recovery-pair.py send --help` on the source. Both sides require the
same bot, zones, epoch, operation and key, as well as mutually authenticated
certificates and pinned peer fingerprints. The sender prints `stored` only
after a second receipt confirms the complete pair. The first, internal receipt
confirms only the backup; an interrupted transfer can leave that backup in
place. Retry with the identical inputs. Interrupted pair staging for that same
bot and operation is checked and cleaned on retry without removing peer sets.
A different backup or journal for the
same operation is rejected rather than overwritten.

Before using a transferred set, run `transfer-recovery-pair.py verify` with
the target directory and matching identity. It rechecks the full backup,
transfer metadata, pair signature and journal snapshot. The existing standalone
backup restore tool does not enforce this pairing; the operator or future
coordinator must run verification before restoring or importing. The `import`
subcommand verifies the pair again, refuses known active agents, and imports
the journal into an initialized, stopped target agent's journal. It does not
restore the database or working tree, establish that they were restored, start
services or authorize activation. Each result has `safeToActivate: false`.

The incomplete-import marker blocks a compatible agent only when it opens that
journal. Older agents, agents configured without that journal, unmanaged
writers and services starting after the point-in-time check require an
independent start fence. Rehearse restore and failure recovery on isolated
infrastructure; the live ownership, pending Telegram updates, external writers,
source freshness and rollback gates remain open.

In [CI run 48042187293](https://github.com/mehrnet/t4panel/actions/runs/48042187293),
two separate network-isolated containers transferred a synthetic capture over
pinned mutual TLS. The first connection ended after the backup was stored but
before the journal arrived; the target withheld the complete-set receipt and
the second transfer succeeded. The target restored the Git tree, private
files, SQL and retained completed/uncertain outcomes into separate state while
leaving a synthetic peer's records intact. This is not a live migration or
evidence that a real bot's writers or Telegram updates have drained.
