# Shared PHP-FPM pools

On 2026-12-10, the dedicated `pizza-next` zone ran test bots `8863203143`
and `8973044179` with shared PHP-FPM masters, lifecycle control and a shared scheduler. The first bot's
owner-facing version selector was exercised through PHP 8.5 → 8.4 → 8.5 while
the bot was stopped and drained; the bot then resumed. These observations do
not establish general provisioning or authorize a customer rollout. See the
[zone record](new-pizza-staging.md).

`scripts/render-fpm-pool.py` renders a pool section for one bot. It validates
the bot ID, PHP version, and normalized zone roots, then derives the tenant
user, worktree, socket, and log paths. Each bot gets a separate FPM pool and
Linux user. A shared PHP-FPM master can include the pool files for its version;
the master is shared by all bots selecting that version. The pool alone does
not provide filesystem isolation: root-owned provisioning must also apply
per-bot worktree, runtime, log and database permissions before a pool is
enabled.

The generated pool uses `pm=ondemand`, two children, a 60-second idle timeout,
and 500 requests per child. Environment inheritance is disabled; only the
bot's ID, worktree, and runtime paths are passed into its pool. FPM worker
termination timeout is left unset. OPcache remains disabled until live-file
revalidation is verified for the shared master.

On 2026-12-10, isolated synthetic FPM masters on `pizza-next` exercised PHP
8.2.36 and 8.5.13 under a 50% CPU quota with two different pool users and no
network. The 24-module fixture's median FastCGI request took about 4.6–4.7 ms
with the cache disabled and 1.2–1.4 ms with it enabled. These are synthetic,
sequential measurements under throttling, not bot throughput or a capacity
estimate. Both versions served stale included code for all eight atomic edits
whose modification timestamps differed only within the same second, despite
checking timestamps every request. With the shared cache API unrestricted,
the peer pool could list cached script paths and request a cache reset; with
`opcache.restrict_api` set to a root-controlled path, those two calls were
denied. The peer could not execute the other pool's unreadable script in this
fixture. The live pools were not changed. The reproducible synthetic fixture
is `scripts/bench-shared-fpm-opcache.py`; run it only in an isolated,
resource-limited environment with `T4PANEL_SYNTHETIC_BENCH=1`.

The [PHP OPcache configuration reference](https://www.php.net/manual/en/opcache.configuration.php)
describes the timestamp and permission settings. A shared FPM master also
shares its OPcache across pools, so cache controls require particular care;
see the [PHP issue on shared FPM cache behavior](https://bugs.php.net/bug.php?id=81704).
Enabling caching still requires immediate and external-write invalidation,
cross-tenant isolation, recovery and real workload tests.

Each pool also exposes an internal PHP-FPM ping response that identifies the
bot and selected PHP version. The root reconciler probes this FastCGI response
after a pool switch; it does not expose the ping route through the public web
router.

`scripts/apply-fpm-pool.py` is a root-only staging helper. It creates protected
per-version config directories, prepares root-owned master and bot log files,
writes a pool under `/etc/t4panel/php-fpm/<version>/pools/`, and validates the
complete version master with that version's FPM binary. Writes are serialized;
the previous pool contents and mode are restored if validation fails. It
reports `active: false` and never reloads or starts FPM. It refuses to stage the
same bot under a second version: the pools share that bot's public socket path.

`scripts/reconcile-fpm-pool.py` is the next root-only candidate. It accepts only
a provisioned bot with an existing root-owned `draining` marker, takes the
exclusive execution lock, records a bounded root-owned transaction journal,
validates the target pool, withdraws the old pool, synchronizes the affected
per-version masters, and confirms the selected bot/version over FastCGI. On a
failed validation, reload or health probe it restores the saved pool files and
returns to the previous master. A process interruption leaves the journal in
place; `recover-all` restores each transaction only while its bot is still
independently drained. An unrecovered transaction for another bot blocks a new
switch, so recovery cannot silently reload a peer bot's pool.

The FPM reconciler does not create the drain marker or stop public ingress and
scheduler launches. The candidate [lifecycle manager](bot-lifecycle.md) now
owns that order, calls route readiness, waits for the scheduler and PHP locks,
and leaves the marker in place while stopped. The agent exposes owner-session
start/stop actions through a root socket bridge. This is installed for the
authorized test bots on `pizza-next`; general tenant provisioning and a full
multi-bot handoff remain open.
GitHub Actions rehearses two test IDs (`8863203143` and `8973044179`) against
real PHP-FPM, including a PHP-version switch, peer-bot availability, injected
reload/probe/validation failures and recovery after a simulated process crash.

`deploy/runtime/php/bootstrap.php` validates that pool identity and paths
match the bot ID. FPM enforces it as an admin prepend for every web request.
CLI jobs must use a managed wrapper that also supplies this prepend; direct
CLI invocations bypass it. The bootstrap takes a shared lock and checks for a
root-owned `draining` marker. A marker blocks executions that reach the
bootstrap; CLI exits with status 75 and web requests return 503. The lock
handle stays scoped to bootstrap state and is released at request shutdown,
instead of being exported as an application global. The file lock is a cooperative drain aid, not a security
boundary against bot code that can unlock its own process lock. The root
manager must fence ingress, stop new scheduled launches, drain or terminate
the bot's workers and jobs, and verify
they have exited before relying on a database or filesystem handoff.

Before enabling a pool, a manager must create a protected runtime directory
and lock file, for example root-owned directories with mode `0750` and a
bot-readable execution lock with mode `0640`. The separate root-owned
PHP-version and scheduler coordination lock is mode `0600`. The bot account
must not be able to write the runtime directory or replace the lock/marker. Add the marker before
waiting for the exclusive lock; remove it only after the bot is resumed.

GitHub Actions validates two pool configs included together in one shared
master config, plus an alternate selected-version config, using the installed
PHP-FPM parser. The runner's one installed FPM binary parses both configs;
this checks generated configuration syntax, not separate PHP runtime builds
for each supported version. CI also checks invalid IDs, versions and roots,
then runs actual PHP script files to verify bot isolation, the drain response,
and that an in-flight execution holds the shared lock. The CI artifact
`t4panel-runtime-config-<version>.tar.gz` contains the pool renderer/stager,
shared-master runner, runtime provisioner, service template, bootstrap and this
document. The complete CI run for the renderer and bootstrap is
[46408610097](https://github.com/mehrnet/t4panel/actions/runs/46408610097).

Worktree ACL changes and Telegram webhook ownership remain outside the
lifecycle manager. The new zone uses these components for two test bots; the
original Botsaz zone has not been switched to them.

`deploy/t4panel-php-fpm@.service` is the candidate one-master-per-version
systemd unit. It validates the config before start and reload, sends PHP-FPM's
graceful reload signal, and allows only the shared master to stop/restart. The
unit is installed on the dedicated test zone. In CI,
`systemd-analyze verify` checks the unit; a real FPM master serves both fixture
bots over FastCGI, rejects an invalid reload candidate while the existing
workers keep serving, and serves both pools after a valid graceful reload.
That rehearsal does not exercise starting the template through systemd or
coordinate it with route readiness, pool withdrawal, or scheduler handoff.

`scripts/provision-fpm-runtime.py` is a root-only prerequisite helper. It
creates or verifies the dedicated `t4b<botId>` system identity, a
router-owned `/run/t4panel-<botId>` socket directory, and a root-owned,
bot-group-readable execution lock under `/run/t4panel-runtime/<botId>`. It
also creates the root-owned mode `0600` `/run/lock/t4panel-<botId>-php.lock`
shared by the selected-PHP switch and scheduler. `/run/lock` may be the
standard root-owned sticky directory; no other writable lock directory is
accepted. It is idempotent and refuses mismatched
tenant accounts, symlinked paths, unsafe ownership/modes, and unmanaged
runtime entries. Its disposable CI fixture is limited to `8863203143` and
`8973044179`. This helper does not change worktree ACLs, stage a pool, start or
reload FPM, publish a route, or manage schedules.
The lifecycle reconciler must order those operations and roll them back as one
transition before any live activation.

The staging helper and its rollback/idempotence checks passed the full GitHub
Actions run [46412349793](https://github.com/mehrnet/t4panel/actions/runs/46412349793).
The uploaded GitHub Actions artifact for commit `5d083f3` has digest
`9ec45062c81815aa84c321f00566835c585ac189142e406e132edd7ea1c40986`.
The shared-master candidate passed full CI run
[46430053415](https://github.com/mehrnet/t4panel/actions/runs/46430053415).
The uploaded GitHub Actions artifact for commit `6c6461c` has digest
`569a9a273732c514f8396d159124257d48fdffc6455ba839c18b250a7f4878d8`.
The runtime provisioner and its two-bot disposable isolation fixture passed
full CI run [46434664769](https://github.com/mehrnet/t4panel/actions/runs/46434664769).
The uploaded agent artifact for commit `d44fc8a` has digest
`sha256:ae5f495548cd4551347632df5be8f9aa97c22fdb610cb5ff96bb5aa8f8059221`.
The transaction reconciler passed full CI run
[46441967205](https://github.com/mehrnet/t4panel/actions/runs/46441967205),
including real PHP-FPM switching, peer-bot availability, injected rollback
failures and recovery after an interrupted operation. The artifact for commit
`3358d86` has digest
`sha256:8605d73a5ec880e96dfa732c9daa79f66582c835ed11174c8c8e28973510ab1d`.

### Fresh Git worktree

On an assigned zone with the agent and router identities installed and a
root-owned, protected `/t4panel` parent, the operator can provision a new PHP
runtime identity and its non-bare Git tree together.

```sh
python3 scripts/provision-fpm-runtime.py "$bot_id" --create-worktree
```

The command stages the empty repository and its inherited ACLs in a root-only
directory on the worktree filesystem. It publishes the tree at
`/t4panel/<botId>` and records its filesystem identity under
`/t4panel/.provision/<botId>`. Repeating the command preserves tenant edits.
If an existing tree belongs to a different provisioning operation, inspect
its ownership and recovery history. The provisioning command refuses to
adopt or replace it. Reboot-time runtime restoration uses the existing
runtime-only invocation. Package installation, database binding, public
routing, webhook admission and scheduling are separate steps.
