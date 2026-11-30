# Runtime filesystem isolation

These notes document prototypes and offline rehearsals. The current
product architecture is the [live working tree](../README.md#target-runtime).


The target uses one live worktree at `/t4panel/<botId>` for the file manager,
PHP-FPM, and CLI jobs. PHP runs as a dedicated bot identity and can read and
write that same tree. There is no read-only release/source copy in the target
model. Keep databases, sockets, and generated credentials scoped to the bot's
runtime identity; keep the tree's parent protected from tenant writes.

The earlier release-based permission and handoff experiments below are
historical rehearsal evidence. They do not describe the selected live-tree
runtime model.

For the dynamic agent registry, keep `/t4panel` root-owned and non-writable by
the agent. Grant the agent read/execute on the parent, then provision access
ACLs separately on each bot root. The agent receives read/write on provisioned
trees; that tree's PHP runtime receives read/write on the same tree; Caddy gets
no filesystem access. The dedicated Nginx router identity gets read-only
access. Default ACLs carry these rights to newly created files and
directories despite the agent service's restrictive umask. Unprovisioned bot
directories remain inaccessible to the agent and other runtime identities.
The opt-in systemd drop-in adds `/t4panel` to `ReadWritePaths`; it does not
replace the per-tree ACL boundary. The ACL helper resets existing extended ACLs
inside its selected tree and rejects hard-linked files, so review the target
tree and runtime account before running it.

A local PHP CLI rehearsal under two distinct numeric identities verified
source reads, writes to each bot's runtime directory, denial of source
writes and renames, and denial of access to the other bot's directories.
Activation still needs to apply this layout. Before running owner-authored
code, verify the actual PHP-FPM and cron workers under the intended process,
network, and database restrictions in a disposable environment.

## Disposable systemd worker rehearsal

A private-network Debian 13 systemd guest ran PHP 8.4 FPM as two independent
tenant services with named UIDs and GIDs. Each FPM instance served a Unix
socket. The same scripts also ran as supervised PHP CLI jobs to exercise
the cron-style execution identity.

Each execution verified source reads, private runtime writes, source write
denial, cross-tenant read and write denial, and TCP socket creation denial.
The tested units used `ProtectSystem=strict`, `ReadWritePaths` for the
tenant runtime directory, `PrivateNetwork=yes`, and
`RestrictAddressFamilies=AF_UNIX`. FPM needed a writable error log in its
own systemd runtime directory.

The actual Botsaz scheduler, database access from these workers, broader
process restrictions, and production activation remain to be verified.

A follow-up Debian 13 guest used socket-only MariaDB with a separate
SELECT grant and Unix-socket identity per fixture schema. Both FPM and
supervised PHP jobs read their own schema, received permission errors for
peer reads and writes, and received EPERM when checking signal permission
on the peer FPM process. The signal check sent no signal. This covers the
tested permissions. Scheduler integration and production activation remain
open.

## Release handoff rehearsal

A disposable Debian guest applied the source and runtime permissions to
two revisions for one fixture tenant. PHP lint and FPM configuration
validation ran before switching a symlink. Invalid PHP and invalid FPM
configuration left the baseline serving. FastCGI requests and systemd
timer jobs then observed baseline, candidate, and baseline after rollback.
The writable runtime marker survived all switches.

Validate FPM configuration under the serving identity with its runtime
log directory available. Resolve the selected source directory to its
immutable revision path before passing `SCRIPT_FILENAME` to FPM. In the
rehearsal, passing the stable symlink to a running worker kept returning
the old revision after the switch. Passing the resolved path fixed the
handoff without restarting the worker.

The drill used a fixture symlink and a systemd timer. Integrating the
activation record, generated serving configuration, and actual Botsaz
scheduler remains open.

The API's `runtimeConfig` reads one atomic activation record and derives
the web script path and Botsaz scheduler job specs from that same revision.
Entrypoints must be PHP files in the staged manifest. The runtime path is
stable across revisions. The actual Botsaz scheduler binary consumed the
generated fixture and sent the pinned path as `SCRIPT_FILENAME` to a local
FastCGI test listener. Publishing and reconciling live service configuration
and recovering an interrupted switch remain open.

## Runtime configuration publication

`publishRuntime` prepares one per-bot JSON document containing the pinned
web path and the Botsaz scheduler job list. It checks the expected revision,
shares the activation lock, and passes the staged document to the runtime
owner's validator. Only successful validation leads to atomic replacement
of `runtime.json`. The scheduler state and log directories are stable
across revisions.

If publication fails, consumers can continue using the previous document.
Retry publication against the currently selected revision, or select the
previous revision and republish it. After a process interruption, confirm
that neither publisher nor activation writer is running before removing
the abandoned `.activation-lock` directory and retrying. Selection and
publication are distinct operations. Runtime consumers must use the
published document as a unit.

A follow-up guest rehearsal used three documents emitted by
`publishRuntime` for the baseline, candidate, and rollback. An isolated
controller replaced the scheduler input atomically with each document and
used its pinned web path for FastCGI. One running Botsaz scheduler picked up
both changes and executed PHP through the same FPM service. Both consumers
observed baseline → candidate → baseline, and the persistent runtime marker
survived. The fixture used direct FastCGI and a local controller script.
Production Nginx configuration and Botsaz runtime owner integration remain
open.

## Runtime switch recovery

`prepareRuntime` builds a candidate without publishing it. The
`switchRuntime` coordinator takes that document, the expected published
revision, and trusted runtime-owner callbacks. The owner must validate
the generated configuration before publication and confirm the serving
revision after reloading. Reload must be safe to repeat.

The coordinator records the previous document before replacing
`runtime.json`. If candidate reload fails, it restores and reloads the
previous configuration. If restoration also fails, the journal remains
and subsequent activation and publication are blocked. After confirming
the writer has exited and clearing any abandoned activation lock, invoke
`recoverRuntimeSwitch` with the same runtime owner. It republishes and
reloads the previous document before clearing the journal.

The journal protects runtime configuration. Reconcile the desired
activation record separately when abandoning a candidate. The concrete
Botsaz/Nginx validator and reload adapter, tenant permission application,
and service verification remain open.

The disposable Nginx runtime owner renders a loopback FastCGI configuration
from the pinned PHP path. It runs Nginx configuration validation before
publishing or reloading, then checks for a successful HTTP response carrying
the expected revision header. The adapter assumes an existing isolated
Nginx master with its own prefix and an FPM Unix socket.

An offline Debian container verified that a candidate returning HTTP 500
triggers journal recovery and restores the baseline response. A healthy
candidate and explicit rollback both passed body checks. The Nginx adapter
does not coordinate Botsaz scheduler reloads or apply production permissions.

The combined runtime owner checks tenant group and source modes, requires
the runtime UID to own its private runtime directory, and verifies that
web and scheduler entrypoints belong to the pinned source tree. Scheduler
jobs must target an existing Unix socket. After Nginx serves the candidate,
the owner invokes a scheduler readiness probe before clearing the rollback
journal.

In the offline fixture, the readiness probe waited for a new PHP execution
marker from the selected revision. Real Nginx, FPM, and Botsaz scheduler
processes passed baseline, candidate, and rollback checks. Unsafe source
permissions blocked preflight. Simulated readiness rejection after a real
candidate execution restored the baseline in both consumers. Production
still needs an operator-owned readiness probe and permission provisioning.

## Provision tenant permissions

`provisionRuntimePermissions` applies the tested layout to a previously
staged release using an explicit non-root tenant UID and GID. Run it as
root under the deployment owner's serialization, on an operator-controlled
tree with trusted ancestors. The source tree must already be root-owned
and free of group or world writes. Symlinks, hard-linked files, and special
files fail preflight. Existing runtime data is accepted only under the
expected tenant identity. An empty root-owned runtime directory can be
converted into the private tenant directory.

The combined offline rehearsal used this provisioner in place of ad hoc
ownership changes. It rejected a symlink, preserved a runtime sentinel
when reapplied, and passed activation and rollback through Nginx, FPM,
and the Botsaz scheduler. Wiring the privileged operation into the
production deployment owner remains open.

Staged deployment accepts an optional `router` object with a numeric
`uid` and a `publicFiles` array of release-relative file paths. On
Linux this uses `/usr/bin/setfacl` on an ACL-capable filesystem. Use
the actual Nginx worker UID and keep it separate from tenant worker
identities. The ACL allows directory traversal and read access to
the listed assets. Other release files, including PHP, stay
unreadable by the router, and writable runtime data stays private.
Keep the allowlist explicit and limited to assets intended for public
delivery. Reapply the router config with an empty list to revoke
asset reads on a staged revision. Ancestors outside the tenant
directory and access to the FPM socket are the operator's responsibility.

Separate numeric identities with cleared supplementary groups verified
the public asset read, directory listing denial, PHP and config read
denial, source write denial, private runtime denial, and revocation.
A follow-up network-disabled Debian container used Nginx with a dedicated
router UID, separate web and cron PHP-FPM worker UIDs, and the real Botsaz
scheduler. Web and cron shared only the tenant source group, used separate
private writable directories, and reached FPM through separate Unix sockets.
Nginx served an allowlisted stylesheet and received permission denials when
direct static requests addressed PHP source or private configuration. Both
PHP workers read their own source, wrote their private markers, and were
denied writes to source or each other's private directories and reads from
a peer tenant's private directory.

The journaled switch served the baseline, candidate, and explicit rollback
in Nginx and both FPM pools. An injected readiness rejection after the
candidate ran restored the baseline, preserved private state, and cleared
the rollback journal. The rehearsal used a fixture config renderer and
readiness callback. Repeating these checks through the installed native
controller with per-worker process restrictions, network policy, and
MariaDB grants in the same fixture remains open.

The scheduler readiness probe now reads bounded tails of the scheduler's
UTC daily JSONL logs. Configure an operator-owned log root and a short,
non-destructive probe job. The combined owner supplies the earliest run
start for each handoff. A qualifying event starts after that boundary,
finishes successfully without timing out, and matches the published bot,
job, deployment, and release commit. Keep the log directory outside
tenant control and use a common clock for the owner and scheduler.
Older scheduler builds omit the release commit and cannot satisfy this
gate. The offline combined rehearsal used real revision-bearing events.

## Combined release and isolation rehearsal

The fixture used a socket-only MariaDB instance with distinct web and
cron accounts authenticated by Unix worker identity. Both workers read
the fixture bot's schema and received MariaDB permission errors for peer
schema reads and writes to the read-only schema. A signal-zero check
against a process running under the peer UID returned EPERM. Both
workers failed to connect to a documentation-range TCP address in the
network-disabled container. This exercised external network isolation
at container scope. Loopback remained available for the Nginx probe.

The filesystem, database, process, and network assertions ran with
real Nginx, PHP-FPM, and the Botsaz scheduler for the baseline, candidate,
explicit rollback, and automatic recovery after readiness rejection.
The fixture supplied its own pool and service configuration. The installed
Botsaz renderer currently assigns `www-data` to every bot's web and cron
workers. Separate pool names and sockets do not isolate workers that share
a UID. Keep owner-authored PHP disabled until the native controller can
generate and enforce isolated worker identities, writable paths, socket
ownership, and per-worker network policy.

## Native worker layout preflight

Run `npm run check-native-workers --workspace t4panel-api -- CONFIG.json`
as root on a disposable Linux zone. Supply an operator-controlled JSON
document with an absolute `root` and a `profiles` array. Each profile
contains `bot`, `web`, and `cron`, with the latter two set to Linux
account names. Include all pilot bots assigned to the layout so the
check can detect reused identities across them.

Use root-owned, non-writable ancestors and a private `0700` directory
at `<root>/<bot>/runtime/web` and `<root>/<bot>/runtime/cron`.
Each worker must own its directory and be able to traverse to it with
supplementary groups cleared. Workers need distinct unprivileged UIDs
and primary GIDs, with primary groups named after the accounts and no
supplementary groups. Reserve these
identities for the pilot workers when provisioning the host.

After the filesystem preflight, run `botsaz-zone check-worker-pools
--state-dir DIR --profiles CONFIG.json` against disposable zone state.
The native renderer checks each selected profile against an active pinned
release. It assigns the distinct accounts and sets each pool's upload,
session, and system temporary directories. It retains router-only web
socket and scheduler-only cron socket group settings. PHP-FPM validates
a temporary config, which is removed without publishing or reloading it.
An offline fixture passed with one profiled bot and a legacy peer.

A follow-up network-disabled container started the exact previewed
configuration using PHP-FPM. FastCGI requests confirmed distinct web
and cron UIDs, private temporary directories, and a healthy legacy peer.
The router account could connect to the web socket and the scheduler
account to the cron socket. Cross-role, unrelated-account, and opposite
worker connections were denied. Both pools denied source writes and
each worker was denied reads from the other worker's private directory.

The fixture re-rendered and reloaded PHP-FPM for a candidate and for the
baseline, waiting for a fresh readiness log after each reload. It checked
both revisions with explicit FastCGI paths and preserved private state.
A fixture wrapper saved the preview config and drove FPM reloads.

Native FPM reconciliation can now load `worker-profiles.json` from the
operator-controlled zone state directory. Install it as a root-owned
regular file with mode `0600`. Its format matches the preflight JSON.
The controller checks pinned scope, distinct OS identities, private
directory ownership, and worker traversal before it publishes a
PHP-FPM-validated configuration. With no profile file, it uses the
legacy pool settings.

A network-disabled container exercised native `pin-source` with these
profiles and real PHP-FPM. A fixture service wrapper delivered FPM reloads
and rejected a candidate reload on demand. Native recovery restored the
baseline pin and both isolated pools, cleared the journal, and left the
legacy peer serving. Per-worker network policy and an end-to-end rehearsal
using the installed service manager remain open. Keep owner-authored PHP
disabled pending those checks.

## Offline FPM network policy

The drop-in at `deploy/offline/botsaz-zone-fpm-network.conf` applies
to the whole PHP-FPM service in a dedicated rehearsal zone. It gives
FPM its own network namespace and allows only Unix-domain sockets.
Every pool in that service inherits the policy. TCP integrations,
including a local Telegram API on a TCP port, require a different
service layout or a scoped Unix-socket integration before rollout.

An offline systemd guest ran the native pin command against the real
FPM unit with the drop-in installed. Both isolated pools could serve
FastCGI and query socket-only MariaDB, and both failed to create IPv4
and IPv6 loopback listeners. The guest's control process could create
an IPv4 listener outside the confined service. Candidate activation,
explicit rollback, and automatic recovery after a rejected reload all
passed. A fixture-specific ExecReload hook injected the failure and
used the normal USR2 signal on successful reloads.

When a worker profile file exists, native pin switches require an active
FPM unit with `PrivateNetwork=yes`, an exact `AF_UNIX` allowlist, and no
pending daemon reload. The offline drop-in runs a startup probe under
the FPM unit's sandbox. The probe checks for a separate network namespace,
successful Unix socket creation, and kernel rejection of IPv4, IPv6,
and netlink sockets. It records the systemd invocation ID in a private
runtime directory. The controller requires a match before writing
deployment state or a rollback journal.

The offline drill rejected switches with the drop-in missing and again
after loading it without restarting FPM. Both attempts left saved state
and generated FPM config unchanged. Restarting FPM ran the probe and
allowed activation and rollback. A cron PHP fatal error occurred during
rollback with OPcache enabled. A follow-up used the standard service-level OPcache settings and disabled
the cache only for profiled pools. Three PHP 8.4 guest runs verified the
effective setting in each pool and passed activation and recovery. Legacy
pools retained caching. The internal cause of the earlier fatal error
and behavior under other production PHP versions remain open.

The operator review gate remains in place for executable source.
A mixed production zone still needs a policy that leaves legacy TCP
consumers operating.

## PHP-FPM compatibility

In a disposable guest, run `deploy/offline/check-fpm-opcache.sh PHP_FPM
CGI_FCGI` as root with the paths to the two binaries. The check starts
a temporary FPM master with private Unix sockets, checks both pools
over FastCGI, and stops the master after the test. It verifies effective
cache settings at request time for baseline, candidate, and restored
baseline configurations. The reload check passed on PHP-FPM 8.3.37 and
8.4.28. Run the native activation and rollback
drill separately for each PHP version used by the pilot.

The controller also recognizes `php-fpm8.4` and `php-fpm8.5` when no
previously supported executable is available. Binary discovery and the
runtime behavior of a PHP release are separate checks. An offline
PHP 8.4.28 FastCGI smoke test confirmed the cache was disabled for the
profiled pool and enabled for the legacy pool. The production zone
version inventory and cross-version rollback matrix remain open.

## Disposable deployment entry point

Run `npm run deploy-runtime --workspace t4panel-api -- switch CONFIG.json`
as the disposable deployment owner. Each switch requires
`operatorReviewedRevision` to match `expectedRevision`. Set it only
after reviewing that exact commit. Keep the config under operator
control. Recovery replays an existing journal and requires no new
review field. The trusted JSON takes `bot`,
`repositories`, `shared`, `output`, `uid`, `gid`, `expectedRevision`,
`expectedPublished`, `deploymentId`, `webEntrypoint`, `jobs`,
`probeJob`, and an `nginx` object (`prefix`, `socket`, `port`).
Jobs use `id`, `entrypoint`, `socket`, and `everySeconds`.

Start with a published baseline and isolated FPM, Nginx, and scheduler
services. The command stages the requested revision or revalidates an
existing stage, checks PHP and entrypoints, provisions tenant permissions,
and runs the journaled switch and readiness checks. It updates the
published runtime document as the serving selection. The earlier
`activation.json` rehearsal remains separate. Do not run independent
publishers against the same disposable runtime.

Use the `recover` action with the same config to replay a pending journal.
For an explicit rollback, use the previous commit as `expectedRevision`
and the currently published commit as `expectedPublished`. This command
targets the standalone loopback Nginx adapter. Production Botsaz controller
integration and schema-aware deployment remain open.

The zone scheduler overlay takes a generated Botsaz scheduler document and
a trusted pinned runtime projection. It changes only the matched pilot
deployment's source directory, script filename, and release revision. Existing
job IDs, sockets, schedules, timeouts, peer jobs, and zone settings are
preserved. The overlay rejects job inventory changes. Reapply it to the
current controller-generated document during reconciliation. There is no
live publisher or reconciler wired to this overlay yet.

### Reconcile a disposable scheduler

Run `npm run reconcile-zone-scheduler --workspace t4panel-api -- BOT DEPLOYMENT TENANT GENERATED OUTPUT RUNTIME`.
Point the disposable scheduler at OUTPUT. GENERATED is the Botsaz
controller's latest scheduler document, and RUNTIME is the trusted
published pilot runtime document. Keep the paths separate and run after each
controller regeneration. The reconciler serializes writers and atomically
replaces OUTPUT after validating the merged inventory. Pass `legacy` in
place of RUNTIME to restore the current generated configuration. Confirm
the writer has exited before clearing an abandoned output lock.

The command republishes scheduler configuration only. The paired Nginx
change and automatic invocation by the controller remain open.

### Paired zone projections

The zone runtime owner reads fresh controller output for each validation or
reload. It scopes the existing Nginx tenant root map to one pilot bot and
applies the scheduler overlay to the same pinned revision. The controller
adapter supplies Nginx validation and both apply callbacks. The journal
restores the previous revision through both callbacks if either one fails.
Regenerated peer jobs are retained during recovery.

The Nginx projection covers the general tenant document root. Exact webhook
locations and separate runtime configuration remain under Botsaz control
and need integration before a live switch. The paired recovery test uses
fixture consumers. No live reload command is wired through this owner.

The disposable zone services adapter validates Nginx with `nginx -t`,
atomically installs both generated files, reloads Nginx, and waits for
the supplied web and scheduler probes. The scheduler stays running and
observes the replaced config. An offline fixture verified an unaffected peer
host, a successful switch, and recovery after web or scheduler verification
failed.

The exact Telegram webhook location proxies to the zone control socket.
Its FastCGI dispatch still uses `InstanceDir/public/index.php`. Web and
cron FPM pools also carry the deployment's original instance and release
environment. The document-root overlay does not cover these paths. A future
pilot integration needs one revision selection for all three consumers and
must preserve the webhook spool and authentication.

The disposable pinned-state writer verifies the pilot bot, deployment ID, and
revision path before atomically replacing the bot's state document. It then
calls the supplied worker reload callback. Use it under the paired switch
journal with the disposable controller as the sole state writer. The journal
reapplies the previous pin during recovery. The existing Botsaz state writer
does not share this lock, so concurrent live controller use remains open.
