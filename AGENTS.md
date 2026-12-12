# t4panel repository guidance

## Architecture and current scope

This monorepo contains the SolidJS owner workspace in `web/`, the TypeScript
central API and Cloudflare login Worker in `api/`, the Rust zone agent in
`crates/t4panel-agent/`, and shared types and routes in `contracts/`. The web
Worker is served from `t4panel.mehrnet.com`; the login Worker is served from
`t4panel-api.mehrnet.com`. Its configured D1 database is still named `t8panel`.
Do not assume the database, installed service paths, or binary names were
renamed merely because the project is now called t4panel.

The browser signs in centrally, receives a bot-scoped zone session, and talks
directly to the assigned zone. Maintain bot and zone authorization at each
agent endpoint. Do not route ordinary file or database operations through the
central Worker unless the contract is deliberately changed.

The target is one bot-owned non-bare Git working tree at `/t4panel/<botId>/`,
one bot-scoped MariaDB database, and a zone-assigned domain. The file manager,
PHP-FPM and CLI jobs use the same live tree; file changes are live, while Git
history and package updates are separate operations. Keep the public router's
mandatory blocked-path policy outside the tree, and keep the authenticated file
manager's view independent of the public policy.

Historical references to Pizza below mean the original Botsaz server at
`85.17.118.197`, unless the new staging zone is named explicitly.

On 2026-12-10, test bot `8863203143` was cold-migrated from the original
Pizza pilot to the dedicated `pizza-next` zone at `150.40.127.15`. Its
authoritative worktree, database, local Telegram state, webhook and shared
scheduler are now on the new zone. Its production browser placement points to
`pizza-next`; the old test-only proxy temporarily relays existing sessions.
The original pilot's PHP worker, webhook listener, timer and panel agent are
stopped. Its worktree drain marker and immutable Telegram-state placeholder
must remain in place. Do not query or reopen the old local Bot API for this
bot, restart its old runtime, or copy its pre-cutover data over the live
target. The source and target private capture directories are recorded in
`docs/new-pizza-staging.md`. Once the target accepted writes, recovery back to
the source requires a fresh, drained reverse capture and a new Telegram
ownership handoff. This migration did not move other customer bots or change
the original Pizza domains.

Later on 2026-12-10, the other approved test bot, `8973044179`, was also
cold-migrated from the original Botsaz zone to `pizza-next`. Its working tree,
database, local Telegram state, webhook and shared scheduler are now on the
new zone, with PHP 8.2 and central placement `pizza-next`. The old deployment
is stopped, its database account remains locked, and its drain marker,
frozen legacy inbox and immutable Telegram-state placeholder must remain in
place. Never reopen its old local Bot API state or overwrite the live target
from the preseed or cutover snapshot. Once target writes began, rollback needs
a fresh drained reverse capture and a new Telegram ownership handoff. The
source and target capture directories contain private data; see
`docs/new-pizza-staging.md`. No customer bot or old Pizza domain was moved.

The previous `pizza-next` panel agent ran the exact `428c1e4` executable, SHA-256
`4c9e7a9c3f277eb20162d1130c7d507e751661f28e4bfcbecf58eca38d8184ea`.
Full CI run 48954952667 and the exact `198c126` to `428c1e4` upgrade,
rollback and session-fence rehearsal 48961431145 passed. The one-off rollout
held both bots' cooperating control, lifecycle and agent mutation locks; the
scheduler, update receiver and router kept their PIDs. Existing sessions,
peer denial, both matching local webhooks and zero pending Telegram updates
were observed afterwards. Its private journal is at
`/root/t4panel-artifacts/session-relocation-428c1e4/agent-upgrade.json`;
it records stages but does not automatically recover an interrupted switch.
At that time the preceding `198c126` release supported the same session state;
older agents must not bypass it. The original revocation rollout enrolled
both bots with zero revocation cutoffs while
the old agent was stopped, preserved their existing sessions, and restarted
only the agent and its dependent control sockets. The scheduler, update
receiver and router stayed running. Owner access, peer denial, both matching
local webhooks and zero pending Telegram updates were observed afterwards.
The zone now uses protected session cutoffs and a root-owned executable pin;
do not start an older agent that ignores those cutoffs or reset their state.
The live migration protocol does not yet transfer cutoffs, and password
rotation is not coordinated with them. An uninstalled candidate carries
cutoffs in authenticated recovery sets and prepared target workspaces; isolated
capture/restore run 48951416672 and two-agent run 48951416096 passed. The
installed agent contains the session access-fence recheck, but the access gate,
epoch fencing, session-aware transfer and cross-zone exchange are not active
on this zone. Do not treat the candidate as an activation or ownership handoff. See
`docs/session-revocation.md` and `docs/recovery-set.md`.

A read-only test-zone inspection found both panel database accounts scoped to
their respective databases, and a distinct scoped account in the first test
bot's literal PHP config. The running agent reports dynamic `/t4panel`
worktrees. The checksum-verified `e4e007e` offline tools also confirmed the
first bot's literal runtime config, panel registry, scoped grants, and the
agent's journal, worktree and database-socket views without changing them.
The account and table-read fence with optional protected panel and
literal runtime bindings is an offline candidate, not an installed service.
Isolated run 48967798979 tested its runtime guard with a real agent and
disposable MariaDB; run 48968359814 combined that fence with synthetic closed
Telegram and session state and prepared an isolated target. It does not prove
that all runtime code uses that config, that other writers are fenced, or that
a source is safe to hand off. No live account was locked by those rehearsals.
See `docs/database-account-fence.md`.

The public workspace runs `c9a71ca`, deployed from workspace CI run
48998180150 as Worker version `1bc67118-e0fc-4af4-b2a1-c0a00e94f273`.
Its 152 current and retained static files and both test-bot routes matched.
It can show recent scheduler output from a compatible agent; the installed
agent has not yet been upgraded to expose that output.
The browser can preserve unsaved edits and avoid replaying writes during a
future session relocation, but the central exchange is disabled and was not
deployed with this static update. The database workspace shows the last
observed tracked-write history count and warns near the limit; the history
listing is not an atomic quota check. See `docs/deployment-2026-12-08.md`.

On 2026-12-12 the exact installed agent was restarted with the durable SQL
write journal enabled for both test bots, after isolated first-enable and
rollback rehearsal 48970452160. Its state is
`/var/lib/t4panel-agent/write-journal` and the coordinating rollout record is
`/root/t4panel-artifacts/journal-enable-428c1e4/rollout.json`. Both bots'
owner sessions, public cross-bot denial, webhooks, PHP and scheduler passed
afterwards. Each completed one zero-row tracked database write; replaying its
operation ID returned the saved result. Do not remove the journal drop-in,
reinitialize or discard the journal, or start an agent that cannot read it.
Earlier stopped-bot backups predate this state. The journal retains at most
512 operations per bot and has no automatic retention or live transfer yet;
this test-zone activation is not a production migration solution. See
`docs/tracked-sql-writes.md`.

Later on 2026-12-12, the checksum-verified `3f929cd` operator tools captured
each running test bot separately with its retained write journal, then resumed
it. The exact installed agent passed isolated backup rehearsal 48975727720;
contained verifier image `06c1695` passed CI run 48975301051. Each live set
and its encrypted, reopened copy restored successfully in a constrained
container with intact Git history, 29 or 72 tables and one completed journal
record. Encrypted copies and the separately stored age and HMAC keys exist
off-zone on the operator workstation. The originals remain plaintext on the
zone. These sets become stale after subsequent activity, omit Telegram and
session state, and are not an authorization to restore or migrate. See
`docs/test-bot-backups.md` and `docs/encrypted-test-backups.md`.

The newer checksum-verified `744000b` test-only backup tools also capture the
selected session cutoff and latest issuance under its lock and enrollment
seal. Exact installed-agent rehearsal 48977360963 and contained-verifier run
48977361113 passed. Each test bot was cold-captured and resumed again; both
new sets and encrypted reopened copies restored in the isolated verifier with
their Git, 29 or 72 tables, inbox, journal and session observations intact.
Encrypted copies were checksum-matched off-zone, and temporary recovery keys
and directories were removed. The captured cutoff may already be stale; do
not overwrite newer session state or treat these sets as an ownership or
Telegram handoff. The original source sets remain plaintext on the test zone.

Later on 2026-12-12, the checksum-verified `572a3e3` backup tools captured
both test bots one at a time and authenticated database object inventories and
exact per-table row counts alongside their journal and session observations.
The original sets and their encrypted, reopened copies were restored using the
matching contained verifier: `8863203143` had 29 tables and 4,842 rows;
`8973044179` had 72 tables and 1,460 rows. Encrypted copies matched off-zone;
temporary zone copies of the keys and reopened plaintext were removed. Both
bots resumed with reachable PHP, active schedules, matching webhooks and zero
pending updates. The verified tools and reports are under
`/root/t4panel-artifacts/backup-inventory-572a3e3-fWXQ5LGj`; see
`docs/test-bot-backups.md` for set paths and limitations. These snapshots are
already potentially stale and do not authorize restoration or migration.
Do not use the new stopped-backup path for databases with sequences or
unsupported table types: a sequence advanced during a disposable read-lock
test. The counts do not verify row values or SQL object definitions.

On 2026-12-12 the user confirmed that `/start` received a reply from both
`@aex_test_2_bot` and `@aex_test_1_bot` on `pizza-next`. Their workers separately
reported recent successful update completion; no message content was read.
This verifies the user's observed replies, not every bot feature or a migration
rollback.

The uninstalled `20d882f` candidate can merge an authenticated session
observation from a schema-4 backup monotonically while a compatible target
agent's access gate and the selected session lock remain held. Exact-agent
rehearsal 48978676109 tested retries and changed inputs. Its verified tools
under `/root/t4panel-artifacts/session-merge-20d882f` authenticated both
current backup observations read-only; no live state was merged and no gate
was enabled. It does not authenticate the entire backup, establish freshness
or source ownership, or authorize opening the gate. See
`docs/session-revocation.md`.

The previous `pizza-next` agent ran the exact `819fc2e` executable, SHA-256
`bc940020155a9d271dc4483021087cf29696b9bf591d285d64357cf6d63a6075`, with the
`12d8d2d` journal-import startup guard and a root-owned policy permitting that
binary. Full agent CI 48980806992 and the checksum-verified operator package
and actual-binary systemd recovery rehearsal 48988724803 passed. The root-only
operator and its checksum-verified archive are under
`/root/t4panel-artifacts/guard-operator-2a5ab17-0QgolSZ0`; its durable operation
record is `/root/t4panel-artifacts/guarded-upgrade-819fc2e/upgrade.json`.
The 2026-12-12 switch held both bots' cooperating fences and preserved their
journal, session cutoffs and existing grants. The scheduler, update receiver,
Caddy and MariaDB kept their PIDs. Both bots reported running, reachable PHP,
active scheduling, matching webhooks and zero pending updates; owner access
and peer denial passed. Running the operator's `--recover` after the switch
confirmed the settled candidate without changing it. This was not a live
interrupted-switch rehearsal; interruptions were tested on disposable systemd
with the exact binaries. No Telegram message was sent.

Keep the startup guard, its policy, executable pin and journal intact. The
previous `428c1e4` agent ignores per-bot import markers: never start it while
an import marker or stage is unresolved. The access gate, epoch fence and
live importer remain disabled, and the importer does not establish a fresh
source, fence PHP or direct database writers, or authorize a migration. See
`docs/live-journal-import.md`.

The shared scheduler still runs the exact `824b603` executable, SHA-256
`6f5256d661efd01c661654195b5f3dca6ebfb5675385f8209b43831f4266cbda`.
On 2026-12-12 its service was restarted on `pizza-next` with
`persistent-output.conf`, which pins this exact release independently of
the agent's mutable `current` link and checks
`/etc/t4panel-scheduler/scheduler-binary.sha256` before startup. Do not remove
the pin or restart the scheduler through the unpinned base unit. The
checksum-verified `c9a71ca` cron runner captures up to 16 KiB per bot in
root-owned, agent-readable files under `/var/log/t4panel-scheduler-output`.
Both bots completed a scheduled run successfully after the switch; no output
content was read. The switch's root-only operator and `rollout.json` are in
`/root/t4panel-artifacts/scheduler-output-c9-wBcokkAb`. The exact installed
scheduler, persistent logging, pinned startup, real PHP and surviving children
passed isolated [run 48999677803](https://github.com/mehrnet/t4panel/actions/runs/48999677803).
The agent now runs `4347ba6` with SHA-256
`a3b0a9c5d996eaa94a16464138638dbde6ec17dffa11c2f54244fea707001090`.
It serves each owner's scheduler log through the runtime report. The existing
startup guard and executable pin cover the new release. Consult the staging
record for the guarded switch and recovery evidence.
Full CI run 48935557523 and isolated upgrade/rollback runs 48937873610 and
48937876722 passed before the switch. On 2026-12-12, a test-zone-only rollout
held both bots' cooperating lifecycle, scheduler, agent-write and PHP locks;
the update receiver and router were not restarted. Both bot states, empty
queued/leased/uncertain inbox counts, owner Git access and peer denial passed
afterwards. Older releases remain stored, but are not safe agent rollbacks
while the session cutoff feature is active; the one-off switch is not crash-journaled.
See `docs/new-pizza-staging.md` and `docs/scheduler-capacity.md` for limits.

Previously, the `pizza-next` agent was `f88f9456dbc187e123af15eace1cf4b61202ac44`,
installed from full CI run 48818379911 after an exact-artifact upgrade and
rollback rehearsal in run 48932328857. Its executable SHA-256 is
`0ce10d129a02b30fe3158e2f7cb0a313fb2dd1abc6f5ef14303c43cb61ea7e36`.
Both test bots' Git history, working-tree changes and historical-file preview
passed through the local agent and public zone HTTPS route, with peer and
unauthenticated requests denied. The shared scheduler, update receiver and
router were not restarted. The previous `8270d6f` release and previous Git
bridge remain stored; an old agent must not bypass active revocations. Its scheduler CLI
preparation helper is the separately tested `3f906ae` version from focused CI
run 48581247506. See `docs/new-pizza-staging.md` for the scoped observations
and do not treat them as customer migration readiness.

A read-only check before that switch found the shared scheduler's
executable was the older `02816b3e34075485f876b3dda151ee52caba0750`, SHA-256
`eca8a5700db7e9095e1a2a5ee82d58d012bfc634c141cb25975cf44e0cafd168`.
It had not been restarted during the earlier agent upgrade. Future scheduler
changes must verify the actual running binary and separately rehearse restart
and rollback, including surviving cron children and peer isolation.

The `pizza-next` update receiver files now match the checksum-verified
`f8bf0f8` artifact from CI run 48601558304. It reports an ephemeral
per-bot last-successful update duration without message content. On
2026-12-11, a later read-only status check
showed a 562 ms successful update for `8863203143`; this does not establish a
user-visible reply. The `198c126` web build passed workspace CI run
48945048747 and is deployed as Worker version
`10a0c530-b902-402a-9865-e9166eacbe8b`. The old hashed assets remain available.
It shows Git history, changes and a selected file's historical text; an owner
can load that text into a clean editor and explicitly save it. Navigation and
session-expiry guards protect unsaved edits, but are not durable drafts. Older
agents report unsupported views as unavailable. The root-owned Git mapping
on `pizza-next` remains limited to the two authorized test bots. Preview is
read-only and is not a snapshot, restore, Git push, or full backup.
On 2026-12-11, each test bot's runtime identity used its selected PHP CLI and
FPM pool to call `getMe` through the TLS loopback Telegram compatibility route.
The local API returned the expected bot ID for each; temporary FPM probe files
were removed. No message was sent. The probes do not establish execution of
the bot's own webhook code, a fresh external response or a user-visible reply.
Historical cutover snapshots for both test bots restored in isolated scratch
databases, but they predate live target writes and are not current rollback
points. The two live PHP-FPM pools have OPcache disabled.

Later, fresh stopped-bot backup sets were captured one test bot at a time using
the checksum-verified `146a9f4` artifact from focused CI run 48639197510. Each
was restored to a network-isolated scratch MariaDB with matching charset,
collation, table count and Git integrity, and both bots resumed. Private copies
of the sets and their authentication key exist outside the zone. The captures
exclude local Telegram server state and do not fence privileged external
writers; they become stale after the bots resume and do not authorize a live
rollback or migration. See `docs/test-bot-backups.md`.
The newer checksum-verified `c4b87b7` test-bot backup artifact from focused
CI run 48641822033 records recoverable lifecycle state under the private
backup journal. A synthetic already-running recovery and a journaled backup
of `8863203143` passed on the new zone; its restored 29-table copy and Git
integrity were checked in an isolated scratch instance. A SIGKILL recovery was
tested only in CI. Ambiguous interrupted states remain for an operator to
reconcile; there is no automatic backup-recovery service.
The newer `130d5cc` backup artifact from focused CI runs 48643158550 and
48643158560 is checksum-verified and staged under `/root/t4panel-artifacts`.
It resumes the bot when possible if writing the journal's resume phase fails,
and validates database identifiers before metadata queries. A read-only zone
preflight authenticated the existing sets; no live capture used this version.
The newer checksum-verified `3b0b9b4` artifact from focused CI run 48716646221
adds bounded disk use and a shared destination-directory lock for stopped
test-bot backups. A synthetic low-space check and a real bounded capture and
isolated 72-table restore of `8973044179` passed on `pizza-next`; its new set
has a checksum-verified off-zone copy. Other writers and older backup tools do
not participate in this lock, so the disk reserve is not an absolute guarantee.
The newer checksum-verified `8159ed1` artifact from focused CI run 48718186509
and full CI run 48718186426
checks restore scratch capacity and serializes cooperating restores sharing
one scratch directory. A synthetic low-space preflight and a network-isolated
72-table restore of the existing `8973044179` set passed on `pizza-next` with
both bots running. The initial headroom does not cap uncompressed tree or
database size; different directories and noncooperating writers are not
fenced, and a forced kill may leave scratch data for operator inspection.
The off-zone `8863203143-d3b5ef3631f6502576e879cdd193f387` copy and its
separately retained key were restored on `pizza-next` with the same artifact:
29 tables and Git integrity passed in a network-isolated scratch database.
The temporary copies were removed. This was not an independent-host failover,
a fresh snapshot or a Telegram state recovery.

The newer contained backup verifier from `b2e5fe3` passed synthetic sandbox
and restore checks in GitHub Actions run 48764942947. Its verified image and
operator tools are staged under `/root/t4panel-artifacts/b2e5fe3` on
`pizza-next`; the loaded platform image ID is
`sha256:bb3d74c4ac931a363097bd4c56663e94dd4c04c0f6d32b6c9d8def6457ea63ef`.
The archive configuration and layer identities matched that image. Both test
backups restored in separate no-network, capability-dropped containers while
the bots remained running. The old direct verifier runs tenant-controlled Git
and SQL as host root; do not use it on a live host. The container shares the
host kernel and does not strictly cap scratch-disk growth. Backups remain
authenticated but unencrypted, stale after capture, and omit Telegram state.

Prefer the newer `9872cb0` contained verifier staged under
`/root/t4panel-artifacts/9872cb0`, whose platform image ID is
`sha256:2ebb0921b20abf577c71a1d436b6e6e18423998a6dab2eb98fa30f673714e5d1`.
The exact packaged tools and image passed GitHub Actions run 48806723838,
including killed-launcher recovery. Both test backups restored on `pizza-next`
using private tmpfs scratch, a 1 GiB memory limit and no swap; a separate zone
probe verified those cgroup settings. A root-protected global lock serializes
new verifier instances, and a journal allows a later invocation to clean up a
recognized orphan. Unknown containers fail closed. Older helpers ignore this
lock. The effective scratch capacity is less than 1 GiB because database and
verifier memory share that limit; oversized restores fail rather than filling
the zone disk. These captures remain stale and omit Telegram state.
The `9872cb0` container still mounts the backup authentication key read-only;
do not use it to inspect untrusted backups. The newer `4365c2b` image and tools
under `/root/t4panel-artifacts/4365c2b` pass the key through stdin rather than a
mount and restored both test backups. Its platform image ID is
`sha256:2e4c90bf330ae2c2ef100b3b4301fb802a06faa35afa9df60bc6534375939fc8`.
The newer `f5de049` image and tools under `/root/t4panel-artifacts/f5de049`
also make the verifier process non-dumpable before it checks the backup. Its
platform image ID is
`sha256:b44f3b327a7849dc6f444b41125e326358bcb2f3ff22b52ebd9331b4afbc3956`.
Run 48809947597 tested that a child cannot open its parent's memory, and both
test sets restored again on `pizza-next`. The key remains in verifier memory;
do not treat a container as protection against a compromised verifier or host.

The operator-only encrypted test-backup tools from `e2d28cc` are staged under
`/root/t4panel-artifacts/e2d28cc`; their archive SHA-256 is
`f00f4e99d72a6de7dce93196a5760801a7610afdb0e7a7d5f05ba084025695b2`.
Focused CI run 48939882650 passed, and both existing test sets were encrypted,
unsealed and independently restored in the contained verifier on `pizza-next`.
Their encrypted copies and the separate age identity were checksum-verified on
the operator workstation; the zone's temporary identity and unsealed copies
were removed. The original plaintext backups and HMAC key remain. The local
identity and encrypted copies share a workstation; this is not redundant key
custody or independent-host recovery. The sets are stale, omit Telegram state
and do not authorize a live restore. See `docs/encrypted-test-backups.md`.

The newer file-writer candidate requires an agent-owned mode-0700 private
staging directory directly under the worktree parent. Provision and verify it
before upgrading an agent; saves, uploads and copies fail closed without it.
The newer staging recovery candidate locks an instance per agent registry and
reclaims only bounded, recognized, unlocked instances; it leaves legacy and
unknown files untouched. Do not equate this with a fence for external writers.
The candidate also requires the staging directory and bot trees to share one
mount inside the agent's systemd sandbox. Separate `ReadWritePaths` binds for
the pilot tree and staging directory cannot provide atomic renames. The
agent also refuses mount crossings when opening a bot root. The
example shared-parent drop-in widens the agent's writable filesystem scope;
review DAC, ACLs and capabilities before any isolated rehearsal or rollout.
Inspect inherited writable paths and the actual namespace; an existing child
mount may require a reviewed configuration reset preserving other exceptions.
The optional `CAP_CHOWN` drop-in applies to the agent's entire writable scope
and is not recorded as installed on Pizza. The newer candidate uses per-worktree
mutexes and advisory locks to coordinate cooperating agents, but does not fence
PHP, cron, older agents, external writers or replaced worktrees.
Do not treat metadata-preserving copies or a sidecar test as a live rollout.

Previous work deployed parts of a writable pilot for `8863203143`; it is not a
complete multi-tenant implementation. Several router, PHP-control, and legacy
service files still contain pilot-specific paths and identities. The shared
scheduler now accepts a validated root-owned tenant roster with an owner-scoped
toggle. The candidate service is not recorded as installed on Pizza and roster
updates are not yet wired to provisioning.
On 2026-12-08, read-only inspection found the test bot's existing panel
database account has another schema grant, and its separate PHP account has an
unescaped database-level wildcard. Do not treat either account as tenant-scoped
or change/revoke the shared credentials until other consumers are ruled out.
The newer per-connection panel grant check is an uninstalled defense in depth;
it does not constrain PHP, direct clients or privileged definer objects. See
`docs/database-grants.md`.
The test-bot scoped database-account provisioner is also uninstalled. It stages
new credentials but never attaches them, and interrupted operations may leave
an account plus a root-only recovery record. Do not use it to rotate or revoke
existing Pizza credentials without an isolated rebinding and rollback rehearsal.
The newer static-pilot preparation helper is also uninstalled. It stages only
an unattached account for `8863203143`; it does not switch PHP or prove that
the former account has no other consumers.
The test-pilot FPM cache helper is an uninstalled candidate. It only targets
the pilot's config in its current local FPM pool, and does not change config,
fence writers or establish that in-flight requests have drained. A verified
invalidation is not authorization to revoke any old database credentials.
The exact `2d1d4b3` reconstruction retry was verified against the existing
private `8863203143` config snapshot without changing it or the live config,
staged credentials or observed services. This point-in-time config copy is
not a full backup or a writer fence and may now be stale.
On 2026-12-08, the exact 910421f preparation candidate created an unattached,
scoped runtime database account for `8863203143`. Its root-only credential and
ready receipt remain in `/var/lib/t4panel-database-credentials` on Pizza. Do
not overwrite that state or claim the bot uses it; no PHP config was changed.
The exact 61a63ea preparation candidate subsequently staged a separate panel
credential for that same bot in the same vault. It is also unattached; both
existing accounts and their broader grants remain active. Do not overwrite or
revoke either old or staged credential as a retry shortcut.
On 2026-12-08 the exact f844b6e probe verified that the prepared runtime
account connects through the pilot's PHP 8.5.13 FPM. The config and service
identities did not change; the probe did not attach the account.
The exact 26dc920 candidate saved a point-in-time preimage of that config in
the root-only credential vault and reconstructed a verified copy under
`/var/lib/t4panel-pilot-config-recovery`. Both contain secrets. Preserve them;
do not print them, overwrite live config from them, or treat them as a full bot
backup or a writer fence. They may become stale after subsequent edits.
The Linux file-lease rehearsal used synthetic GitHub runner files only. It is
not a live transaction or authorization to change the pilot's credentials.
The scheduler handoff is disabled: unit file hashes and `NeedDaemonReload=no`
do not prove which settings systemd loaded when timestamps were preserved.
Consult `TODO.md`, `docs/shared-scheduler-pilot.md`, and
`docs/workspace-operations.md` for scope and limits. Do not present a single
table export as a complete database or bot backup.

The opt-in tracked SQL write journal covers query writes, inline-cell edits,
single-row changes, selected-row batch deletes and single-table imports;
other mutations remain untracked. It is active on the two-test-bot zone as
recorded above, and is not installed on a customer zone. Its operation records
are outside the bot worktree. Never
reinitialize missing or restored journal state as a fresh journal, discard
records to make room, or assume an indeterminate write rolled back. Preserve
the journal during recovery and zone transfer. Other database mutation endpoints
still have untracked outcomes. See `docs/tracked-sql-writes.md`.
The older `t4panel_backup_agent_guard.AgentGuard` intentionally rejects an
agent with this journal configured. Use the compatible journal-aware identity
checks; do not remove the journal merely to make an older rollout helper pass.
The offline journal transfer helper is an uninstalled test-bot candidate. It
requires the agent to be stopped and leaves an incomplete-import marker that
blocks startup only when a compatible agent opens that journal. Older binaries
and configurations without the journal need an independent start fence. Do not
stop a shared production agent to use this helper; it does not establish source
drain, current ownership or completeness.
The paired offline recovery capture and transfer also remain uninstalled. They
hold the journal lock during a backup and authenticate the backup and retained
write outcomes together, but do not fence PHP, cron, direct writers or older
agents. An authenticated pair is not authorization to activate a target.
An uninstalled workspace preparation candidate combines an authenticated
recovery set's worktree, SQL snapshot, inbox and write outcomes in private
staging. It does not import SQL, deploy the tree, restore the local Telegram
state or establish source freshness or safe activation.
New version-2 backup manifests retain source ownership, modes and extended
attributes, including ACLs. The ordinary recovery copy does not apply them. Do not
activate a restored tree until tenant identities and access rules are safely
mapped; older version-1 backups do not contain this metadata.
The identity-mapping candidate can apply an operator-provided mapping to a
separate private recovery copy and verify it against the authenticated set.
It does not prove that the target accounts belong to the bot or authorize
SQL import, publication to a live tree, Telegram handoff or activation.
The newer optional target check observes the named dedicated tenant account,
group and allowed service principals, but does not attest the running pool or
scheduler, keep identities unchanged, or authorize activation.
Mapping multiple legacy owners to one destination is an explicit opt-in.
Merged named access ACL entries are accepted only when redundant or equivalent
to the mapped owner/group; merged named default ACL entries are rejected.
Inspect the entire source access policy and target memberships before opting in;
do not infer safety from a sample or silently enable it for a recovery.
Fresh metadata mapping requires effective `CAP_CHOWN`, `CAP_DAC_OVERRIDE` and
`CAP_FOWNER`; those capabilities and root privilege are not a source fence or
authorization to change a live tree.
The offline complete-package candidate binds a copied recovery set and mapped
worktree to a separately authenticated local Telegram state archive. It does
not establish simultaneous capture, source drain, Telegram closure or target
activation. It is uninstalled and limited to the approved test bots.
Its complete-package target check verifies the package before observing the
tenant account, but remains a point-in-time account check, not a service or
source-drain attestation.
The coordinated closed-state capture candidate holds cooperating bot locks
and checks recorded Telegram closure during backup, inbox and state capture.
It cannot fence legacy or external writers and cannot prove the local Telegram
server remains closed; do not treat it as authority to switch a live bot.
The associated uninstalled pinned-mTLS transport verifies all components and
the operation-bound receipt, but neither proves source completeness nor
establishes exclusive Telegram ownership at the destination.
The newer test-bot coordinated-capture candidate also holds cooperating
lifecycle, scheduler/PHP, intake and agent locks, but it does not prove that
legacy or detached workers, direct writers or Telegram have drained. Its
results remain explicitly non-activatable. Do not install it on Pizza until the
exact deployment and independent source fences have been verified in isolation.
An experimental private set can also include the durable update inbox under
its dispatcher lock. It remains uninstalled, omits Telegram local-server state
and has no integrated restore; its pinned-mTLS complete-set transport is an
isolated candidate. It does not establish source completeness or authorize
activation.
The newer bot-fenced capture candidate is also uninstalled. It observes one
running agent and holds the selected bot's sealed agent-write fence, but the
operator-supplied executable hash and process checks do not prove that every
writer or Telegram delivery has drained. Do not use it to bypass the live
handoff gates or change Pizza's shared services.

The opt-in dynamic database registry, root-only pilot writer and fresh-install
provisioner are CI candidates and are not recorded as installed on Pizza.
They require protected registry files and per-bot mutation fences; the writer
is limited to the two approved test bots and pins its serialization lock to
protected device/inode state. The newer candidate also requires sealed per-bot
mutation locks for the registry; the seal option applies to all bot writes
served by that agent. The explicit test-bot adoption helper can seal a
previously identified lock; its supplied inode is an operator assertion, not
proof of writer drainage. Do not initialize over existing or partial
state, assume database grants are isolated, or restart a shared agent to enroll
a customer. See `docs/agent-contract.md` and `TODO.md`.

The intended runtime uses t4panel-wide management services and a shared
scheduler, with bot-specific runtime identities, PHP version selection, and
execution isolation. Do not introduce a permanent systemd service or timer per
bot as the target design. The new zone's shared scheduler now runs both
authorized test bots; customer bots remain on Botsaz.
Follow `docs/shared-scheduler-pilot.md` and do not start it alongside an active
legacy timer for the same bot.

On 2026-12-11, the active `pizza-next` agent had neither the optional access
gate nor the epoch fence configured. Password rotation or removal prevents new
sign-ins, but existing stateless zone sessions can refresh until the original
eight-hour renewal deadline. Do not silently enable epoch enforcement: doing so
invalidates existing legacy sessions. Focused CI run 48757534123 tested the
current central/zone behavior in an isolated fixture; see `docs/browser-access.md`.
The later opt-in session cutoff is now enabled for both test bots, with
root-owned enrollment seals and a pinned-agent startup check as recorded
above. It is not coordinated with central password changes or live zone
transfers; do not describe either as immediately revoking sessions.

The test-bot webhook observation socket is installed on the new zone. Its
reported URL state and pending count are only a point-in-time local Bot API
observation; they do not prove delivery, ownership, or a drained queue.

## Live safety

A separate t4panel-only zone at `150.40.127.15` is documented in
`docs/new-pizza-staging.md`. It now hosts both authorized test bots, so
changes to its shared services can affect them. Use
disposable infrastructure for disruptive rehearsals and verify the current
state before changing it. The original Pizza domains and customer
placements must remain unchanged until feature parity and migration readiness
are established, with a separately authorized customer rollout.

Only `8863203143` (@aex_test_2_bot) and `8973044179` (@aex_test_1_bot) may be
inspected or changed for live development and testing. Preserve all other
Botsaz customer deployments. Reject unknown or empty bot IDs before dispatch,
and verify the exact bot ID, current zone, runtime ownership, and action scope
before any live action. Only the designated test bots may have downtime for a
cold migration. Do not send Telegram messages to users as a test without an
explicit instruction to do so.

Run shared-service changes, service restarts, load tests,
destructive tests, and failure injection on isolated infrastructure. For a
live rollout, preserve other bots, establish the current owner and recovery
path, validate the exact candidate, and verify the affected test bot after the
change. Never treat a staged artifact or a local test as proof of deployment.
The historically used host `5.8.32.19` currently runs Miyan and other active
services; do not use it for further t4panel rehearsals unless it is separately
re-isolated and approved.
Preserve Telegram pending updates by default and avoid two active webhook or
scheduler owners. Do not put credentials or bot data into logs, fixtures,
documentation, commits, or tool output.

The legacy inbox and journal transfer candidate binds both zone names and the
operation in a shared-key authenticated bundle. It remains uninstalled, and
the binding is not an independent zone signature or proof that historical PHP
work, Telegram delivery, or external database writers have drained.

## Development and verification

Do not build t4panel on this machine. Use GitHub Actions for builds, checks,
database integration tests, scheduler tests, and agent artifact packaging;
see `.github/workflows/ci.yml`. Inspect the actual run result and artifact
checksums before treating a build as verified. Read-only inspection and edits
are fine locally. Run any remaining isolated deployment rehearsals on separate
infrastructure without compiling on this machine.

TypeScript uses strict checking. The source checker enforces a 250-line source
file limit and 50-line function limit. Rust source files are limited to 250
lines; unsafe Rust is forbidden and Clippy enforces the configured function
length and complexity limits. Keep lockfiles in sync with dependency changes.
Use scoped, deterministic fixtures and exercise authorization, cross-bot
denial, conflict handling and rollback where applicable.

## Deployment and records

Build and deploy the web, central API, and zone agent independently. Their
current source may be ahead of what is live: in particular, database-wide table
search, extended schema metadata and the shared scheduler have not been
verified as active in the Pizza agent. Verify the actual deployed version and
bindings before relying on a capability. After deploying, verify the specific
service and record what changed, what was tested, and any unactivated pieces.
Never mark a TODO item complete solely because an implementation exists in the
repository; distinguish local tests, pilot deployment and full rollout.
