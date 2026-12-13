# t4panel: remaining work and rollout

The goal is to replace Botsaz with t4panel, while preserving each bot's ID,
URLs, database, files, Telegram updates and scheduled work. The repository
contains a SolidJS web workspace, a TypeScript central API, and a Rust zone
agent. The browser authenticates centrally and then communicates directly
with its assigned agent using a bot-scoped session.

Only `8863203143` (@aex_test_2_bot) and `8973044179` (@aex_test_1_bot) are
in scope for live development and testing. The user has allowed cold-migration
downtime for these test bots only. Keep all other Botsaz customers untouched;
run shared-service changes, destructive tests, restarts, load tests and failure
injection on isolated infrastructure. Validate the exact bot ID and current
runtime owner before any live action. Do not send test messages to other users.

A checked box describes the exact work stated in that box; it does not imply
that an entire feature, production deployment or migration is complete.
Deployment observations below are the last recorded state, not a fresh health
check. Verify actual services, versions, grants and ownership before acting.
Historical references to Pizza mean the original Botsaz zone unless the new
staging zone is named explicitly.

## Current state

- [x] Prepare the separate t4panel-only staging zone, without changing old
  Pizza DNS or production bot placements. Swap, isolated services, staging
  HTTPS, seven PHP versions, synthetic workspace isolation and a reboot were
  verified. See [the staging record](docs/new-pizza-staging.md).
- [ ] Complete Botsaz feature parity, broader delivery coverage, backup and
  recovery, capacity testing and operator controls before moving old domains
  or proposing any production bot migration.
- [x] Privately preseed and restore the authorized `8863203143` test bot's
  working tree and database on the new zone without stopping its source. The
  copies are intentionally quarantined and are not a consistent cutover
  snapshot; see [the staging record](docs/new-pizza-staging.md#test-bot-preseed).
- [x] Prepare that test bot's isolated standby worktree, database accounts,
  PHP 8.5 pool, webhook inbox and scheduler configuration on the new zone.
  Its route and scheduler were fenced while the source owned Telegram.
  A network-isolated copy responded to a synthetic update and ran its cron
  against a fake Telegram API. The test bot's stopped fence and shared services
  survived a new-zone reboot. The subsequent cold cutover is recorded below.
- [x] Publish a separate read-only workspace preview for the test bot. It
  now authenticates against the current central credential and is restricted
  to that bot; the temporary copied password digest was removed. Install and
  exercise the bounded session bridge, including an actual pre-cutover session.
- [x] Cold-migrate `8863203143` to `pizza-next` with a drained tree and SQL
  snapshot, a closed Telegram state transfer and a test-bot-only source fence.
  Its webhook, shared scheduler, workspace writes and old-session relay are
  active. Eleven inbound updates reached durable completion receipts with no
  queued updates at the time checked. On 2026-12-12 the user confirmed that
  both test bots replied to `/start`; the worker separately reported a recent
  successful completion for each bot. Write-aware rollback remains open.
- [x] Cold-migrate the second approved test bot, `8973044179`, from the shared
  Botsaz runtime to `pizza-next`. A drained fresh capture restored all 72
  database tables, the worktree and closed local Telegram state. The old bot
  remains stopped and fenced; the new webhook, PHP 8.2 scheduler, owner login,
  file/database access and cross-bot denial were checked. No source updates
  were pending during capture; ten legacy completion markers are retained as
  unverified. A network-isolated copy responded through a fake Telegram server;
  a user-visible reply was later confirmed by the user; write-aware reverse
  migration remains open.
- [x] Preserve the selected PHP CLI version and managed bootstrap for scheduled
  child processes. [Focused CI run 48549338560](https://github.com/mehrnet/t4panel/actions/runs/48549338560)
  and [full CI run 48549338609](https://github.com/mehrnet/t4panel/actions/runs/48549338609)
  passed for `4f5bdbd`; the checksum-verified scheduler files are active on
  `pizza-next`. A network-isolated Faoxima rehearsal used the installed runner
  to finish a synthetic broadcast through a fake Telegram service; no real
  recipient was contacted.
- [x] Recover an interrupted PHP CLI configuration setup without leaving a
  permanent two-link file. Focused [CI run 48581247506](https://github.com/mehrnet/t4panel/actions/runs/48581247506)
  passed interruption and concurrency checks for `3f906ae`; the verified
  helper is installed on `pizza-next` and both test bots completed subsequent
  scheduler runs. It is not evidence of full scheduler handoff readiness.
- [x] Log the age of a new Telegram message or channel post when the zone first
  accepts it durably and it is at least 30 seconds old. Retries, edits and
  callbacks were covered in [CI run 49077733376](https://github.com/mehrnet/t4panel/actions/runs/49077733376).
  On December 13 the receiver module from that artifact was installed on
  `pizza-next`. Both registered webhook targets matched and both authenticated
  health checks returned 204. Telegram and local pending counts were zero before
  and after the receiver restart. See [delivery timing](docs/update-delivery-timing.md).
- [x] Measure and show the last confirmed update processing time per bot.
  [Full CI run 48601558335](https://github.com/mehrnet/t4panel/actions/runs/48601558335)
  and [focused run 48601558304](https://github.com/mehrnet/t4panel/actions/runs/48601558304)
  passed for `f8bf0f8`; the receiver and web artifacts are deployed on the test
  zone and workspace. The metric excludes inbox waiting and is ephemeral. A
  later read-only status check on 2026-12-11 observed a 562 ms successful
  update for `8863203143`; it did not inspect content or confirm a reply.
- [x] Check the live test bots' PHP CLI and FPM compatibility paths to the
  local Telegram API without sending messages. On 2026-12-11 each bot's
  dedicated identity called `getMe` through HTTPS on loopback with its selected
  PHP version; the local API returned HTTP 200 and the expected bot ID. The
  temporary FPM probes were removed. This is not proof of bot webhook code,
  a fresh external response or a visible reply.
- [x] Restore both test-bot cutover snapshots into separate disposable,
  network-disabled databases on the new zone. Their 29 and 72 recorded table
  counts matched; the first snapshot also retained its Git history. These are
  historical snapshots and cannot recover later live writes.
- [x] Cold-capture fresh, authenticated backups of both test bots one at a
  time on `pizza-next`, with the other bot left running. The worktree, Git,
  SQL, database defaults and durable inbox were captured under cooperating
  fences. Focused [CI run 48639197510](https://github.com/mehrnet/t4panel/actions/runs/48639197510)
  passed for `146a9f4`; the exact artifact was checksum-verified on the zone.
  Each set restored in a separate network-isolated MariaDB, with 29 and 72
  tables respectively, matching collation and valid Git history. Both test
  bots resumed; workspace and cross-bot denial checks passed. Private copies
  and the key were also retained off the zone. These snapshots exclude local
  Telegram state, do not fence privileged external writers and become stale
  as soon as the bots resume; they do not authorize a cutover or rollback.
  See [test-bot backup operations](docs/test-bot-backups.md).
- [x] Record an in-progress cold test-bot backup and provide a conservative
  operator recovery command. Focused [CI run 48641822033](https://github.com/mehrnet/t4panel/actions/runs/48641822033)
  passed for `c4b87b7`, including SIGKILL during capture, peer availability,
  changed lifecycle state and ambiguous transitions. The exact artifact was
  checked on `pizza-next`: an already-running test bot's synthetic recovery
  record was cleared without a state change, and a journaled cold backup of
  `8863203143` resumed and restored in an isolated database. Both bots and
  cross-bot denial passed afterward. Interrupted operations with ambiguous
  state still require operator reconciliation; no automatic recovery service
  is enabled. The newer `130d5cc` candidate resumes on a journal-write
  failure when possible and validates database identifiers before querying;
  focused [backup run 48643158550](https://github.com/mehrnet/t4panel/actions/runs/48643158550)
  and [database-fence run 48643158560](https://github.com/mehrnet/t4panel/actions/runs/48643158560)
  passed. Its checked artifact is staged on the zone, where it authenticated
  both existing sets and rejected an invalid database identifier without a
  database connection. No cold capture was run with this newer artifact.
- [x] Bound disk use for the operator-only stopped test-bot backup. The
  `3b0b9b4` candidate serializes captures using the same protected directory,
  checks free space before stopping a bot, and caps SQL, archive and inbox
  snapshots. [Focused CI run 48716646221](https://github.com/mehrnet/t4panel/actions/runs/48716646221)
  tested low space, concurrent attempts, each size limit and a reserve failure
  during a dump. The exact artifact was checksum-verified on `pizza-next`;
  a synthetic low-space preflight left both bots running, and a bounded
  `8973044179` backup resumed and restored 72 tables in isolated MariaDB.
  Its off-zone copy matched by checksum. Other writers or older backup tools
  are not serialized, and the headroom check cannot reserve disk against them.
- [x] Check disk headroom during isolated test-bot backup verification and
  serialize restores sharing a scratch directory. Focused
  [CI run 48718186509](https://github.com/mehrnet/t4panel/actions/runs/48718186509)
  and [full CI run 48718186426](https://github.com/mehrnet/t4panel/actions/runs/48718186426)
  passed for `8159ed1`. The focused run covered low-space, concurrency,
  extraction and interrupted-import checks. The verified artifact restored the
  existing 72-table test-bot set
  on `pizza-next` with network isolation while both bots remained running.
  Uncompressed restore size is not capped, unrelated writers are not fenced,
  and forced interruption can leave scratch files for operator cleanup.
- [x] Verify that the retained off-zone copy and key for `8863203143` can be
  authenticated and restored. The `8159ed1` artifact restored its 29-table
  snapshot and Git history to a network-isolated scratch database on
  `pizza-next`; both bots stayed running and temporary copies were removed.
  This is not a fresh snapshot, independent-host recovery or Telegram handoff.
- [x] Verify a disposable live PHP edit through the file manager and routed FPM
  pool for both test bots. The next requests observed the edit; OPcache was
  disabled, so cache-enabled revalidation and performance remain open.
- [x] Rehearse shared OPcache with isolated synthetic PHP 8.2 and 8.5 pools on
  the new zone. Same-second edits served stale included code; an unrestricted
  peer could inspect cached script paths and reset the shared cache. A
  root-controlled API restriction blocked those actions in the fixture. The
  live pools remain uncached; see [shared FPM pools](docs/shared-fpm-pools.md).
- [x] Enable confirmed table and index SQL changes on the new zone agent.
  Full [CI run 48577423625](https://github.com/mehrnet/t4panel/actions/runs/48577423625)
  passed for `8b7e32c`; sidecar checks preceded the rollout, and a disposable
  `8973044179` table was created, written and removed through the public zone
  endpoint after the upgrade. The browser's empty-database query screen passed
  focused [run 48583093128](https://github.com/mehrnet/t4panel/actions/runs/48583093128)
  and its checked artifact is deployed as Worker version
  `6205bb05-8d13-4de0-b733-e5b2779152f8`; the new and retained assets and
  database route matched. MariaDB DDL is not transactional.
- [x] Install shared PHP version control for `8863203143` on `pizza-next`.
  The owner endpoint reported seven installed versions and a stopped test bot
  switched 8.5 → 8.4 → 8.5 and resumed with healthy PHP, scheduler and webhook.
  The managed runtime's Faoxima path compatibility was exercised separately
  with an isolated `8973044179` copy and a fake Telegram server. Full customer
  provisioning and package parity remain open.
- [x] Exercise the same shared PHP selector for `8973044179`: stop the test
  bot, switch 8.2 → 8.3 → 8.2, and resume it. The peer stayed running and both
  test bots subsequently reported reachable PHP and matching local webhooks
  with zero pending updates. This does not establish version compatibility for
  every unmodified Faoxima feature or support arbitrary bots.
- [x] Monorepo, workspace contracts, code-size checks and CI are in place.
- [x] The web and central login Workers have separate custom domains;
  the central Worker uses D1 `t8panel` for credentials and placement.
- [x] Deploy the verified `6a1c112` workspace and retain the prior hashed
  assets for open browser sessions. See the [deployment record](docs/deployment-2026-12-08.md).
- [x] Deploy the verified `71b7e75` workspace with compatibility for the
  installed pilot's older health report. Existing browser assets were retained.
  See the [deployment record](docs/deployment-2026-12-08.md).
- [x] The browser supports bot-scoped sign-in, multiple accounts and direct
  zone token refresh. File saves are bound to the account that opened them.
- [x] Correct the owner overview to say that saved files update the live
  working tree and link to single-table row import/export. Workspace
  [CI run 48719164360](https://github.com/mehrnet/t4panel/actions/runs/48719164360)
  and [full CI run 48719154991](https://github.com/mehrnet/t4panel/actions/runs/48719154991)
  passed for `c8e750e`; the verified web artifact was deployed as Worker
  version `1000c86d-1e16-4b5b-8945-f830d72bf026`. All 51 current and retained
  assets and both test-bot SPA routes matched. Full database/bot backups and
  Git access remain separate unfinished features.
- [x] File and database browsing and selected write operations exist for the
  first pilot. The recorded Pizza pilot includes a live working tree for
  `8863203143`; verify its present contents and runtime owner before use.
- [x] The agent source supports bounded static mappings and an opt-in dynamic
  per-bot registry beneath a configured parent. CI run
  [46327177698](https://github.com/mehrnet/t4panel/actions/runs/46327177698)
  verified the packaged HTTP candidate, including late directory creation,
  scoped edits and cross-bot denial. The current candidate is installed on the
  separate new Pizza staging zone, not the original Pizza agent.
- [x] Enable dynamic worktrees on an isolated zone using the opt-in service
  drop-in and per-bot ACL provisioning helper. The helper passed CI run
  [46331049194](https://github.com/mehrnet/t4panel/actions/runs/46331049194),
  including restrictive-umask writes, read-only Caddy access, cross-bot and
  unprovisioned-tree denial, ACL rollback, and hardlink rejection. The exact
  packaged agent passed the same per-bot ACL fixtures under the unprivileged
  `t4panel-agent` identity in CI run
  [46334030193](https://github.com/mehrnet/t4panel/actions/runs/46334030193),
  including a bot directory added after agent startup. The ACL helper now
  targets a dedicated Nginx router user; the exact agent/ACL fixture,
  including trusted-parent rejection, passed CI run
  [46337456961](https://github.com/mehrnet/t4panel/actions/runs/46337456961).
  Systemd apply and Caddy-to-Nginx routing now pass on an ephemeral GitHub
  runner; these services are now installed on the separate staging zone and
  are not active on the original Pizza. The idempotent activation helper validates the complete
  parent ACL and refuses unexpected grants. Full CI run
  [47492833949](https://github.com/mehrnet/t4panel/actions/runs/47492833949)
  passed the activation fixture and the complete suite for `8d0336fe`; all
  six artifacts passed checksum verification. Its runtime archive SHA-256 is
  `fab933287321a474a4fbf8f5d2dee953ebad2d28ef7a0e7f9038eab740658c4c`.
  The activation and ACL helpers are included in the runtime-config artifact;
  full CI run [47496699271](https://github.com/mehrnet/t4panel/actions/runs/47496699271)
  passed for `fed9f12` and all six artifact checksums verified. Its runtime
  archive SHA-256 is
  `8cc970bc9576cc1c2b753b6c89520ed3676e79fafe8da1b4e7a609dbd7604020`.
- [x] The repository contains database-wide table search and expanded index
  and foreign-key metadata. The web view has an older-agent fallback.
- [x] Rehearse the exact static CI candidate against the installed Pizza
  binary on a separate server, including synthetic database access,
  cross-bot denial, an upgrade and rollback. See the [rehearsal record](docs/agent-upgrade.md#static-candidate-rehearsal).
- [x] Rehearse the exact latest static CI candidate through install, feature
  checks and rollback on isolated infrastructure. The current candidate was
  not activated on Pizza; see the [latest rehearsal](docs/agent-upgrade.md#exact-latest-ci-candidate-rehearsal).
- [x] Rehearse distinct verified CI agent artifacts through systemd upgrade
  and rollback while retaining an unresolved write journal and routing policy.
  [Isolated run 48024052042](https://github.com/mehrnet/t4panel/actions/runs/48024052042)
  covered `3dd3807` → `fcc35dc` → `3dd3807`, authorization and a peer service.
  The baseline was not Pizza's installed executable; live rollout is separate.
- [ ] Deploy and verify the agent changes for table search and schema metadata
  through a scoped rollout. These changes are not recorded as active on Pizza.
- [x] Rehearse a temporary loopback-only read-only agent for `8863203143`
  without restarting the shared Pizza agent or changing the test-bot runtime.
  On 2026-12-08 the exact `5ce5db4` agent from
  [CI run 48035932389](https://github.com/mehrnet/t4panel/actions/runs/48035932389)
  passed authentication, peer denial, test-bot table search and one table's
  schema-metadata checks with write features disabled. The existing agent PID
  and the three observed test-bot unit states remained unchanged; the sidecar
  and staged binary were removed. The helper at `d1f8acf` passed restricted
  MariaDB and disposable systemd tests in
  [run 48040575524](https://github.com/mehrnet/t4panel/actions/runs/48040575524).
  A later read-only grant inspection found that the panel account can also
  read and write a different database. The test bot's separate PHP account has
  an unescaped database-level wildcard. Neither account was changed because
  other consumers of these shared credentials have not been ruled out. This is
  not a deployment, browser test, or migration-readiness proof.
- [x] Add machine-readable agent build identity and verify the revision and
  target in the CI-packaged binary; continue to verify artifact hashes.
- [x] A shared scheduler pilot exists with a selected-PHP CLI runner, UTC
  minute scheduling, overlap locking, and bounded status reporting.
- [x] Make the shared scheduler pilot honor the root-owned bot drain marker,
  stop new launches, and report `paused` only when its runner lock is clear,
  including after a scheduler restart. The isolated GitHub Actions container
  test checks initial pause, a surviving cron child, and resume contention.
  Full CI run [46453672471](https://github.com/mehrnet/t4panel/actions/runs/46453672471)
  passed on candidate `2c14e7f4cc2ae65826c4ff87e5f4bf5af02de845`; its packaged
  agent artifact digest is `sha256:8c2807a981fb8782d81b6d7a675bcf84624a7c40876c53bdd42f712ad6ae186e`.
- [x] Generalize the scheduler candidate to a root-owned tenant roster, derive
  per-bot identity and active PHP version, and rehearse multi-bot operation in
  GitHub Actions. Full CI run
  [46543087188](https://github.com/mehrnet/t4panel/actions/runs/46543087188)
  passed on candidate 29450bb43356ccb0d052e17966208af949932fd0. The packaged
  agent digest is
  sha256:94a4c1658d0567b4f3b866200901e785e29b6407872c81fbbceed90cfdf22645.
  Capacity policy, API roster updates, installed systemd handoff, webhook
  control and live activation remain separate gates. See
  [shared scheduler](docs/shared-scheduler-pilot.md).
- [ ] Complete the scheduler handoff and full runtime supervision. Both
  authorized test bots now use the shared scheduler on `pizza-next`.
  Durable lifecycle state fences the candidate PHP
  bootstrap, shared scheduler and legacy cron runner, but general webhook
  registration and automated systemd handoff remain open. See [scheduler pilot](docs/shared-scheduler-pilot.md)
  and [lifecycle control](docs/bot-lifecycle.md).
  The uninstalled Botsaz draft also fences selected lifecycle and webhook
  operations; [CI run 47649073313](https://github.com/mehrnet/botsaz-zone/actions/runs/47649073313)
  exercised fenced ingress and replay with synthetic inputs. Durable inbox
  transfer, old-worker drain and live activation are still unproven.
  The draft records uncertainty before coordinated webhook execution as well;
  [Botsaz CI run 47649712049](https://github.com/mehrnet/botsaz-zone/actions/runs/47649712049)
  passed for `74577fc`. This records possible work and does not prove drain.
  The draft now reserves generations durably; its
  [CI run 47649236020](https://github.com/mehrnet/botsaz-zone/actions/runs/47649236020)
  tested reuse and incomplete reservations. Recovery from an old policy
  directory and historical work remain open.
  A read-only Pizza inspection on 2026-12-05 found `8863203143` on its active
  per-bot timer, with service drop-ins and a fragment differing from the pinned
  handoff candidate; `8973044179` appeared in the running Botsaz scheduler's
  generated roster. The shared t4panel scheduler was not installed. These are
  point-in-time observations, not proof of a drained or current owner. The
  newer candidate rejects shared-scheduler enable and forward handoff while the
  known Botsaz scheduler unit is installed or cannot be checked. This preflight
  does not fence later service changes or in-flight work; a bot-scoped Botsaz
  adapter and runner-level fence are still required.
  The uninstalled runner now requires a root-owned per-bot PHP entrypoint
  document rather than assuming `cronbot/run.php`. It supports a relative PHP
  path within the tenant tree and rejects unsafe ownership and paths. No
  owner-facing editor, per-job schedule or argument support is wired yet.
  Selecting `cron/cron.php` does not prove Faoxima CLI compatibility. The
  newer uninstalled shared-service candidate tracks descendants in delegated
  bot cgroups and checks them during scheduler recovery and lifecycle drain;
  its real package behavior and safe coexistence with Botsaz remain open.
  An uninstalled Botsaz-side dispatch-fence candidate now exists in
  [draft PR 1](https://github.com/mehrnet/botsaz-zone/pull/1); its
  [CI run 47580882808](https://github.com/mehrnet/botsaz-zone/actions/runs/47580882808)
  passed for `d80efff66d9967c046f1886a16119c10a399f9f3`. It serializes automatic
  and manual FastCGI dispatch against generation-checked transitions, binds
  policies to lock identities, persists uncertainty and preserves sealed,
  bot-scoped settings across configuration regeneration, rejects stale settings
  generations, and supports a 2,048-bot settings roster. Offline preparation
  refuses existing known services; it does not prove that other launchers or
  PHP work have drained. Live activation, process-generation acknowledgments,
  worker/descendant drain verification and recovery remain open. See
  [handoff contract](docs/botsaz-scheduler-handoff.md).
  An opt-in startup-seal process observation is CI-tested in Botsaz
  [run 47582343425](https://github.com/mehrnet/botsaz-zone/actions/runs/47582343425)
  for `1c0ff2c2ada40f1ed6ba01f583203fbecef62850`. It uses a fresh challenge,
  Unix peer PID and expected executable digest, and reports drain as unknown.
  The coordinator, production service identity checks and bot-scoped
  acknowledgment remain open.
  A disposable systemd rehearsal for all three synthetic roles passed in
  [Botsaz CI run 47582860596](https://github.com/mehrnet/botsaz-zone/actions/runs/47582860596)
  for `a1c72ec9f1e0170bef9c27dd9d4f89da7cd67909`. It verified the CI-built
  executable and active MainPID, rejected stale scheduler/control PIDs after
  restart, and rejected a mismatched seal. The agent was held during initial
  local catalog fetch. Production units, a coordinator and bot transition
  acknowledgment are not verified; execution drain remains unknown.
  A read-only coordinator candidate passed
  [Botsaz CI run 47583586671](https://github.com/mehrnet/botsaz-zone/actions/runs/47583586671)
  for `51d68e521b5efd4bef38bb81bdbcd276d302ca22`, checking the bot lock and
  transition generation with independently inspected systemd/process identities
  around all three challenges. Wrong generation, binary digest and busy-lock
  cases were rejected. It does not acknowledge the transition or establish
  drain; no live deployment was made.
  The three known processes now provide bot-generation-scoped observations to
  a root peer while the coordinator holds the bot lock. This passed
  [Botsaz CI run 47583947368](https://github.com/mehrnet/botsaz-zone/actions/runs/47583947368)
  for `4898a5d07cdc46b02571425c068972fd1cbfd2e1`, including disposable systemd
  services, incorrect generation and unprivileged-peer rejection. It does not
  establish a complete dispatcher inventory or PHP drain and remains uninstalled.
  A disposable real PHP-FPM rehearsal passed in
  [Botsaz CI run 47615037108](https://github.com/mehrnet/botsaz-zone/actions/runs/47615037108)
  for `95539f3163eafbfd7f9382a75f03c416f5d93f29`: a worker continued after
  client disconnect while the actual cron bootstrap rejected a competing
  request, and a separate process-enabled fixture retained a detached child
  after response completion. Read cancellation is now prompt, but does not
  establish execution drain. Production pool identity, descendant boundaries,
  safe uncertainty recovery and cutover are still open.
  In [Botsaz CI run 47615336640](https://github.com/mehrnet/botsaz-zone/actions/runs/47615336640),
  a separate process-enabled fixture using the same bootstrap found the cron lock
  remained unavailable while the detached child was outstanding and became
  available after it finished. This observed behavior does not prove that every
  child retains the lock or that historical production work has drained.
  [Botsaz CI run 47643014575](https://github.com/mehrnet/botsaz-zone/actions/runs/47643014575)
  passed for `95e33233a6f66b961caab8018e7ebc84897d7e1d`, exercising separate
  real FPM masters in delegated bot cgroups, master failure, supervisor restart,
  target-only drain and a responsive peer. It also kept an old-pool worker
  outside the new boundaries. This is a disposable rehearsal, not a deployed
  supervisor, and it cannot establish that historical production work drained.
  The draft now includes an opt-in root-only shared FPM supervisor with fenced
  config preparation, cgroup launches, boot-bound identity, conservative status,
  response probes, explicit transition-only termination and empty-boundary
  reset. [Botsaz CI run 47646002504](https://github.com/mehrnet/botsaz-zone/actions/runs/47646002504)
  passed for `6e2ac910951e225996ed506b5731dd3611d5e913`, including real FPM,
  unprivileged-peer rejection, restart and isolation. That revision was not
  installed or connected to scheduler routing; existing shared-pool work remains
  unknown. Read-only Pizza inspection on 2026-12-06 confirmed the matching live
  PHP bootstrap hashes and the test-bot roster and timer observations documented
  in the handoff contract. No production service was changed.
  The inspected legacy instance and its execution and cron lock files for
  `8973044179` are owned by `www-data`; the identity can replace those locks
  via the writable parent. Do not treat them alone as a secure handoff proof.
  [Botsaz CI run 47647366837](https://github.com/mehrnet/botsaz-zone/actions/runs/47647366837)
  passed for `4927ec23019134cc129dfc3dcee2b3e870bba0a2`, combining the three
  synthetic dispatcher observations with the supervisor and exercising pinned
  Mirzabot and Faoxima cron entrypoints in network-isolated synthetic tenants.
  The fixtures have no customer database and do not establish full package or
  Telegram behavior. Read-only inspection found the current shared FPM master
  uses `/usr/sbin/php-fpm8.2`; the binary hash is recorded in the handoff
  contract and must be rechecked. At that revision scheduler routing and
  historical recovery remained unimplemented; no candidate was activated on Pizza.
  [Botsaz CI run 47647868205](https://github.com/mehrnet/botsaz-zone/actions/runs/47647868205)
  passed for `c51af6c75f897f040b941f1b16ddbc1fb0aed069`, including rollback
  to a new generation and exact candidate packaging. The downloaded archive
  verified as `d9376873d3ac5ec5b698cc29c178def4361af7db24d87de4394062dfdaccf3a9`.
  The archive is experimental and has not been installed or activated.
- [x] Add an opt-in, fenced legacy cron route to a verified per-bot FPM
  connection in [Botsaz draft PR 2](https://github.com/mehrnet/botsaz-zone/pull/2).
  Full [Botsaz CI run 47814963535](https://github.com/mehrnet/botsaz-zone/actions/runs/47814963535)
  passed for `6b5cd2a50d6db67e0b60370902b4186b95aaaa7c`; the matching
  [cross-runtime run](https://github.com/mehrnet/botsaz-zone/actions/runs/47814963531)
  also passed. The runner exercised an unprivileged, restricted systemd scheduler,
  automatic and manual jobs, pinned Mirzabot and Faoxima cron entrypoints,
  wrong identities and generations, a substituted socket, disconnect, restart,
  and an unaffected peer. The package checksum verified as
  `179153ab3bad08ca01b9da0907714247c36daaaba0b973ea116ba09b99636689`;
  its CI merge checkout `0d635a623fc97b8a518a38b98f13093b5d968b0e` has the
  same source tree as the draft head. The route and supervisor remain uninstalled.
  They do not account for old shared-FPM work, public requests, all local Bot API
  callers, or complete ownership transfer. A read-only check at 11:57 UTC on
  2026-12-07 found the `8863203143` t4panel PHP and webhook units active, its
  cron timer waiting and its cron service inactive at that instant. This is not
  a health or drain proof; no service was changed.
- [x] Rehearse a protected, ordered webhook journal in
  [Botsaz draft PR 4](https://github.com/mehrnet/botsaz-zone/pull/4). Full
  [CI run 47831746462](https://github.com/mehrnet/botsaz-zone/actions/runs/47831746462)
  and [cross-runtime run 47831746336](https://github.com/mehrnet/botsaz-zone/actions/runs/47831746336)
  passed for `03dfb17`: synthetic ingress and replay used real FPM, preserved
  sequence across a broker outage, rejected a tenant spool symlink, held later
  updates behind an uncertain execution and left the peer responsive. New
  journals start unreviewed; read-only status does not expose payloads. The
  downloaded experimental package checksum is
  `5919da5a691bf946ea2501ea8a433d7ea4aa58a5f31f7a727779d9e5e8fe6b14`;
  CI checkout `1bfb0bd8fc252f1d4e41951ecfff78fbbe0ba9c2` has the same tree
  as the draft head. The candidate is not installed or active.
- [x] Rehearse a fenced combined capture of historical and protected webhook
  inboxes in [Botsaz draft PR 5](https://github.com/mehrnet/botsaz-zone/pull/5).
  Full [CI run 47834808044](https://github.com/mehrnet/botsaz-zone/actions/runs/47834808044)
  and [cross-runtime run 47834808050](https://github.com/mehrnet/botsaz-zone/actions/runs/47834808050)
  passed for `b9ee72d`, including conflicting or missing entries, changing
  sources, sequence gaps, and import into the pinned t4panel candidate. The
  checksum of the experimental package is
  `978b0d2fc16cf85f492eaa25800c0fcf109eaab88f660bfb00e6ec745c892153`;
  CI checkout `3515de063586e4debe80005b18f666ab1b7df9ea` has the same source
  tree as the draft head. The capture leaves the source journal in place; it
  does not establish historical drain, Telegram ownership, complete source
  capture or a portable journal rollback. Neither draft is deployed.
- [x] Capture and verify a portable protected webhook journal paired with its
  authenticated inbox in [Botsaz draft PR 6](https://github.com/mehrnet/botsaz-zone/pull/6).
  Full [CI run 47838437787](https://github.com/mehrnet/botsaz-zone/actions/runs/47838437787)
  and [cross-runtime run 47838437851](https://github.com/mehrnet/botsaz-zone/actions/runs/47838437851)
  passed for `4434199`, including the exact CI-built binary, portable copies,
  altered or mismatched snapshots, private permissions and an uncertain
  execution. The package checksum is
  `6e86848c2afb1a76f98bae95180640477888504ec3013f4f072774c58deb4da4`;
  CI checkout `4cb8ddf258d78dcf5042ed8fd2dcc1a45b6d2b24` has the same tree
  as the draft head. The copy deliberately omits ephemeral locks and is not
  an authorization to start a bot or evidence of source drain.
- [x] Rehearse restoring a paired journal into a fresh offline zone in
  [Botsaz draft PR 7](https://github.com/mehrnet/botsaz-zone/pull/7). Full
  [CI run 47842309571](https://github.com/mehrnet/botsaz-zone/actions/runs/47842309571)
  and [cross-runtime run 47842309213](https://github.com/mehrnet/botsaz-zone/actions/runs/47842309213)
  passed for `e64e457`, including the exact built binary, an interrupted
  publication, retained prior state, a peer bot, and a hold enforced by
  automatic and manual scheduling and the isolated FPM broker. The rehearsal
  also observed PHP continuing after a successful FastCGI response; that
  response does not establish drain. The experimental package checksum is
  `16a03c23353f04969771bfb0c7cf3cc6f149c205536135b8840ffcdf453323d1`;
  CI checkout `83bfc4aa521efd6ba7f37ec99bdc5eb80bddfd80` has the same tree
  as the draft head. The candidate is uninstalled, never removes its hold,
  and does not authorize cutover; older binaries cannot enforce that hold.
- [x] Rehearse delegated per-bot cron descendant tracking with the installed
  shared systemd unit on a disposable GitHub runner. Full CI run
  [47566950623](https://github.com/mehrnet/t4panel/actions/runs/47566950623)
  passed for `85608ba364cf722fd32099c6d05a5d843c9a74c7`, including a killed
  supervisor, detached child, scheduler restart, no overlapping run, and a
  continuing peer. All six artifact checksums verified; the runtime archive
  SHA-256 is `b8dcffe13c56bfae25c6dd6a09b8676065e3efd445c161c02f8d5bfe12c8c80a`.
  The fixture uses synthetic PHP, not live bot code or Telegram. The candidate
  remains uninstalled, and Botsaz drain/ownership coordination is still open.
- [x] Recheck the known Botsaz scheduler before each production-mode shared
  cron dispatch. Full CI run
  [47569474264](https://github.com/mehrnet/t4panel/actions/runs/47569474264)
  passed for `969265431be70c606e31bff16cb169d4f15bac0c`; the disposable systemd
  fixture rejected both active and installed-but-inactive external units for
  each synthetic tenant. All six artifact checksums verified; runtime archive
  SHA-256 `cae1353ee1bd3de8fc6e6c14ae8aed37910f0cf80999ffdd44169cb16718b0b5`.
  The check is not atomic with Botsaz activation and does not drain work. The
  candidate is uninstalled; see [handoff contract](docs/botsaz-scheduler-handoff.md).
- [x] Rehearse revision retirement after an idle bot disable, with a separate
  peer revision and a required root-owned runner lock. Full CI run
  [46703010030](https://github.com/mehrnet/t4panel/actions/runs/46703010030)
  passed for `9b66b4e6a35f83795829e37dfa83e4737396400c`; all six downloaded
  artifact checksums verified. The agent archive SHA-256 is
  `52a77ede1a433cf633aab1212ea74ff947341a79747b5a81864d8848b5ec64b4`.
  None of these candidates has been activated on Pizza.
- [x] Reconstruct retired disabled entries to acknowledge repeated disable
  requests without re-enabling them, and reject a journal disappearing at open.
  Full CI run [46703650350](https://github.com/mehrnet/t4panel/actions/runs/46703650350)
  passed for `71e41e714596b8a88a0e9180549805ee2593673d`; all six downloaded
  artifact checksums verified. The agent archive SHA-256 is
  `ad0dc91dac3dea38840cf0a416794d8edced83271fcceec2e110f43cf4944c3d`.
- [x] Enforce the combined enabled and retiring roster limit in the writer and
  agent parser. Full CI run [46704013562](https://github.com/mehrnet/t4panel/actions/runs/46704013562)
  passed for `2d62df4f04727ac86df1d424a45b484be9f747be`; all six downloaded
  artifact checksums verified. The agent archive SHA-256 is
  `72833eaf8a2a777254469a9ff73673e34917ac7886231eefa50e2474f327eb1a`.
  Reservations surviving across multiple roster changes remain a separate limit.
- [x] Rehearse disable retries across a scheduler restart, support legacy
  enabled entries without revisions, and keep unacknowledged or active drains
  pending. Full CI run [46706573387](https://github.com/mehrnet/t4panel/actions/runs/46706573387)
  passed for `0690b4474fba9c71603dcc3c19d106a95dadf92c`; all six downloaded
  artifact checksums verified. The agent archive SHA-256 is
  `d28ae5766d6e1154fbe24eb3ca8ef53a1f07f249b64816cb952d73ff88686ae4`.
  The candidate agent and scheduler have not been activated on Pizza.
- [x] Refuse scheduler startup and automatic reinitialization after the whole
  state directory is lost, using a separately provisioned seal. Full CI run
  [46711201028](https://github.com/mehrnet/t4panel/actions/runs/46711201028)
  passed for `86403f93482ae03411595931aa129a25e2d35cee`; all six downloaded
  artifact checksums verified. The agent archive SHA-256 is
  `1e830b70f90e1a8c1ffec870288e21044a5b7f53c582877e644427a4800a6bef`.
  The seal is not installed on Pizza; interrupted provisioning and loss of
  both the seal and state still require operator recovery.
- [x] Seal an existing offline scheduler journal without overwriting its
  reservations. Full CI run
  [46714501046](https://github.com/mehrnet/t4panel/actions/runs/46714501046)
  passed for `1e08cfbab4cb63e33196d8868a77702105dd35c4`; all six downloaded
  artifact checksums verified. The agent archive SHA-256 is
  `a5e57857e9539c2dae5347ffb79ef82b622ccad2be62623696dbffae9a9306e1`.
  Validation cannot establish completeness of state that was lost earlier;
  this candidate remains uninstalled on Pizza.
- [x] Warn when a database query write has an uncertain outcome after a
  connection or service failure. The CI-built web artifact from run
  [46706573387](https://github.com/mehrnet/t4panel/actions/runs/46706573387)
  was deployed to `t4panel.mehrnet.com` as Worker version
  `985bf976-ae53-434f-bd32-926d6e805507`; the live index and referenced assets
  matched that artifact. Durable result tracking remains open.
- [ ] Reconcile older README and runbook descriptions with the actual live
  pilot. Historical local-API, read-only snapshot and pre-cutover guidance is
  now labeled in the principal runbooks, but other dated deployment and
  credential instructions still need verification against the installed zone.

## 1. Authentication, placement and pilot isolation

- [x] Implement scoped owner sessions, zone grants and direct browser refresh;
  test invalid credentials, token expiry and cross-account access.
- [x] Exercise owner authorization and placement failure using synthetic
  fixtures. Preserve the no-secret audit logging checks.
- [x] Exercise password rotation, credential removal, retained sessions,
  refresh deadlines and cross-bot denial using the central Worker code, a
  SQLite-backed D1 fixture and a real disposable zone agent. Focused
  [CI run 48757534123](https://github.com/mehrnet/t4panel/actions/runs/48757534123)
  passed for `78d1803`. Existing tokens remain usable until the original
  eight-hour renewal deadline; password changes do not immediately revoke them.
- [x] Check the two test bots' D1 placements and zone HTTPS access without
  changing credentials. Both were `live` on `pizza-next`; short-lived test
  grants accessed their own files, refreshed and were denied access to the
  peer bot. This did not test a fresh central login or live revocation.
- [ ] Verify current zone placement and direct HTTPS access for each approved
  test bot, including grant revocation and cross-bot denial.
- [ ] Verify account rotation and revocation semantics end to end, including
  existing zone tokens and refresh deadlines; document any bounded revocation
  window.
  The opt-in explicit bot-wide session revocation feature is enabled only on
  `pizza-next` for the two test bots. The `198c126` agent passed
  [full CI](https://github.com/mehrnet/t4panel/actions/runs/48945013131),
  [exact-binary upgrade, session and downgrade checks](https://github.com/mehrnet/t4panel/actions/runs/48947104788),
  and [synthetic HTTPS ingress](https://github.com/mehrnet/t4panel/actions/runs/48947105065).
  Existing sessions, both test bots, peer denial and zero initial cutoffs were
  verified after the switch; no real session was revoked. State records a
  durable issued-time watermark, is protected by separate enrollment seals,
  and the service pins the executable. Password changes remain uncoordinated,
  previously unseen exchanges across clock rollback need a stronger fence,
  and the live transfer protocol does not yet carry cutoff state. The
  uninstalled session-aware capture, transfer, prepared package and fenced
  target merge passed isolated [capture and restore](https://github.com/mehrnet/t4panel/actions/runs/48951416672)
  and [two-agent session checks](https://github.com/mehrnet/t4panel/actions/runs/48951416096).
  The deployed `819fc2e` agent contains the required fence recheck; the
  preceding `428c1e4` was tested in the earlier
  [exact-binary upgrade and rollback](https://github.com/mehrnet/t4panel/actions/runs/48961431145).
  The gate and session-aware transfer remain inactive. A disabled-by-default
  central exchange and browser recovery candidate passed isolated agent,
  worker and browser tests; trusted ownership and a complete browser-session
  migration are not yet established.
  The `ab3e8e2` workspace was deployed after [workspace CI](https://github.com/mehrnet/t4panel/actions/runs/48963191591)
  tested Chromium, concurrent refreshes and moves, a revocation/refresh race,
  unsaved edits and no write replay. The relocation route is disabled and the
  central Worker was not changed by this deployment.
  See [session revocation](docs/session-revocation.md).
- [ ] Remove pilot-specific allowlists and hard-coded paths only after a
  bot-scoped registry and isolation have been implemented and tested. Do not
  widen the live test scope as part of this cleanup.

**Exit gate:** both approved test bots have independently authorized access;
revocation and stale placement fail safely without affecting other bots.

## 2. Live files, public routing and Git

- [x] Implement pilot file listing, bounded previews and downloads, atomic text
  saves with conflict checks, and scoped create, upload, copy, move and delete.
  See [workspace operations](docs/workspace-operations.md) for limits.
- [x] Keep the bot working tree separate from the public blocked-path policy;
  implement route-rule validation and preview.
- [x] Verify persistent route-rule editing and safe apply in CI. Run
  [46361391688](https://github.com/mehrnet/t4panel/actions/runs/46361391688)
  passed the packaged-agent policy API, multi-bot Nginx apply, revision health
  probe, rollback, interrupted-transaction recovery and source/package checks.
- [x] Rehearse the root-owned apply/recovery systemd services, policy path
  trigger, and Caddy-to-Nginx proxy chain on an ephemeral GitHub runner. CI run
  [46365727410](https://github.com/mehrnet/t4panel/actions/runs/46365727410)
  exercises the unit files and path-triggered apply, then sends allowed,
  blocked, and withdrawn requests through the pilot Caddyfile. No zone has
  these services installed.
- [x] Add the root-only `public-router-readiness.py` transition helper. It
  refuses enable before the bot worktree and PHP socket are ready, verifies
  the applied inventory, and restores the prior marker on apply failure. CI
  run [46369847794](https://github.com/mehrnet/t4panel/actions/runs/46369847794)
  passed the complete check workflow, including readiness rejection without a
  PHP socket, enable/disable through Caddy, and marker restoration after an
  injected apply-command failure.
- [x] Rehearse the candidate lifecycle manager, which calls the readiness
  helper and drains the scheduler and PHP execution locks. Full isolated
  systemd/socket/Caddy withdrawal and restart passed in
  [CI run 46528747825](https://github.com/mehrnet/t4panel/actions/runs/46528747825)
  for commit `8e30846db75a6277d39bc14949ffac2e0ef7a726`. Its agent artifact
  digest is `sha256:eb6bfebd7b808fb4528f144f84700ae4df9c95985fb3773d8d79f8aa6edbc84e`.
  This is an isolated CI rehearsal only; the bridge is not installed on a live
  zone, and Telegram webhook registration is unchanged.
- [x] Rehearse the Caddy systemd sandbox, internal TLS and proxy ingress on an
  isolated GitHub runner. CI run
  [46531318895](https://github.com/mehrnet/t4panel/actions/runs/46531318895)
  passed for commit `d7196878a79169e37778ba4afed251715b02684c`. It starts the
  repository Caddy service with its production sandbox, verifies Caddy cannot
  read the tenant worktree, and exercises HTTPS proxying through route stop and
  restart. The artifact digest is
  `sha256:84e67287003e2fc7d19a49b6580ca0e317b2f6caad5c71854d88161432d8a5be`.
  This does not verify a live zone's DNS, public origin certificate or
  Cloudflare settings.
- [x] Rehearse real origin TLS, DNS and Cloudflare ingress on isolated zone
  infrastructure. On the separate new Pizza staging host, a new proxied
  hostname with strict origin TLS served a synthetic PHP tenant through Caddy,
  the router and FPM, and denied its private configuration file. A deliberate
  bad origin certificate produced HTTP 526. The temporary route and tenant
  were removed; no production domain or bot was changed. A generic Python
  HTTP client encountered Cloudflare error 1010, so non-browser compatibility
  remains to be evaluated before using this configuration for bot traffic.
- [x] Rehearse synthetic browser traffic through a temporary Cloudflare Quick
  Tunnel and the browser Caddy proxy using the exact verified agent. Focused
  [run 48086548957](https://github.com/mehrnet/t4panel/actions/runs/48086548957)
  checked HTTPS, CORS, token exchange and refresh, bot isolation, file edits and
  conflict handling. This is not a production DNS or origin-TLS rehearsal.
  The updated rehearsal also passed for the exact `362dfb0` agent in
  [run 48121808137](https://github.com/mehrnet/t4panel/actions/runs/48121808137),
  after separately checking the local Caddy proxy. Two earlier attempts could
  not establish public tunnel readiness; no live zone was changed.
- [x] Repair the test zone's public readiness markers after restricted-umask
  lifecycle operations and verify public static content and PHP-FPM through
  both hostnames. See [the outage and live checks](docs/new-pizza-staging.md#public-web-route-after-a-restricted-umask-start).
- [ ] Roll out the verified router only for the designated test bots after
  the isolated-zone Caddy/TLS rehearsal. Existing generated-router isolation
  tests passed [CI run 46337239236](https://github.com/mehrnet/t4panel/actions/runs/46337239236)
  and [46337456961](https://github.com/mehrnet/t4panel/actions/runs/46337456961).
- [x] Omit a missing bot worktree from router reconciliation while retaining
  healthy peer routes; continue to reject symlinked worktrees. Full run
  [46696026965](https://github.com/mehrnet/t4panel/actions/runs/46696026965)
  passed for `fe420ec7d60e428579260785ed435ce744d8954c`; all five downloaded
  artifact checksums verified. Agent archive SHA-256:
  `f6676643163e5761f42051ecf1694c0013014064330f473a54de15dedcc6697c`.
  The candidate router has not been installed or reloaded on Pizza.
- [ ] Prevent symlink escape from a bot's public root. The Caddy `file_server`
  model does not sandbox symlink targets. The repository's fixed Pizza pilot
  candidate proxies through Nginx with `disable_symlinks on`; GitHub Actions
  checks the exact Nginx config against host and sibling symlinks. This
  candidate has not been deployed. The generated multi-bot candidate now uses
  the same boundary in source and passed disposable CI integration tests. It
  still needs upstream Git import tests and live provisioning verification
  before public routes are opened. See
  [router versioning](docs/router-versioning-next.md).
- [x] Exercise the generated router as its unprivileged service identity with
  two Git worktrees, distinct PHP-FPM users and the worktree ACL helper. Full
  run [46629521531](https://github.com/mehrnet/t4panel/actions/runs/46629521531)
  passed for `852cfa6959cf57f4ef279034d5758fc1fe50f6b7`, including peer-file
  denial from PHP, public symlink denial and blocked Git metadata. All five
  downloaded checksums verified; agent archive SHA-256:
  `177d5bc11e493c25b641958508204e2a2712999088b5182945ffef36c1cafbce`.
  The fixture uses local commits, not an external upstream import; production
  provisioning, origin ingress and live rollout remain open.
- [x] Repeat the PHP and router isolation rehearsal with worktrees cloned from
  disposable local bare Git origins. Full run
  [46633354715](https://github.com/mehrnet/t4panel/actions/runs/46633354715)
  passed for `f8cdda6e80a87121bfe1ad044646d9924af9ccf2`; all five downloaded
  artifact checksums verified. Agent archive SHA-256:
  `5638c1be3a6a57da0bde3d0e7163f086b86ceb47e4396ec388b1b12566afffce`.
  This does not test remote untrusted origins, update/merge behavior or live
  provisioning.
- [x] Provision a fresh tenant identity and private non-bare Git tree through
  the operator command. Concurrent creation, idempotent retries after edits,
  router read access, agent write access, peer denial and refusal to recreate
  a missing published tree passed the `tenant-worktree` job in
  [CI run 49077733376](https://github.com/mehrnet/t4panel/actions/runs/49077733376).
  See [fresh Git worktree](docs/shared-fpm-pools.md#fresh-git-worktree).
- [ ] Finish general bot-scoped working-tree provisioning and ownership. Verify
  PHP, cron, the file manager and the public route all use the same live tree,
  reconcile runtime-user ACLs automatically, and prove peer filesystem and
  process isolation with disposable bots. The manual ACL helper is not a
  substitute for provisioning integration.
- [ ] Verify live edits and OPcache revalidation without per-edit restarts;
  handle external concurrent writers and preserve file permissions safely.
- [ ] Rehearse ownership-preserving file saves with the opt-in `CAP_CHOWN`
  agent configuration on an isolated zone. The candidate rejects a save if it
  cannot preserve ownership, ACL and mode, and checks observed metadata before
  rename. The capability applies to the agent process and its descendants;
  its complete writable filesystem scope, tenant ACLs and subprocesses must
  be assessed before use. Direct external writers and crashes still need
  coordinated handling. Do not change Pizza's shared agent for this rehearsal.
  The exact `48592ac` candidate passed full
  [CI run 48106727942](https://github.com/mehrnet/t4panel/actions/runs/48106727942),
  all six artifact checksums and isolated upgrade/rollback
  [run 48111700792](https://github.com/mehrnet/t4panel/actions/runs/48111700792).
  A temporary loopback sidecar on Pizza then saved a synthetic file owned by
  the authorized test-bot identity, preserving owner, group, mode and ACL and
  denying a peer grant. The existing services and test-bot config were
  unchanged. The sidecar was removed; it was not a live-agent upgrade or a
  test of concurrent tenant processes.
- [ ] Rehearse the private staging candidate with real tenant permissions and
  provision its agent-only same-filesystem directory before any rollout.
  It covers saves, creates, uploads and copies; a tenant-controlled destination
  and direct rename/delete operations still require concurrency coordination.
  A candidate now bounds cleanup of abandoned versioned staging instances;
  legacy and unrecognized leftovers still need a separate recovery procedure.
  The recorded Pizza agent uses `ProtectSystem=strict` with a writable bind
  for the pilot tree only. The candidate now checks mount IDs because a
  separately writable staging bind cannot be atomically renamed into that tree.
  The example shared-parent drop-in widens writable scope and requires a
  separate assessment of the agent's ACLs, subprocesses and capabilities.
  The candidate reports editing as temporarily unavailable when staging cannot
  be opened safely, while leaving readable files visible to the owner.
  The exact `57ffd77` candidate passed full
  [CI run 48116294850](https://github.com/mehrnet/t4panel/actions/runs/48116294850),
  all six artifact checksums, and upgrade/rollback
  [run 48120744205](https://github.com/mehrnet/t4panel/actions/runs/48120744205).
  Its file mutations serialize per opened worktree, and the isolated tests
  checked concurrent peer saves and supported file attributes. The agent
  archive SHA-256 is
  `86e7776bf49c3d744291dfbeeb55b81859998b372219cccbad91223fd07741b9`.
  The candidate is not installed on a live zone.
  The later `7f39dc4` candidate separates read-only readiness checks from
  staged mutations and uses locked per-agent instances for bounded recovery
  after a crash. Full [CI run 48135680264](https://github.com/mehrnet/t4panel/actions/runs/48135680264)
  passed, including multiple agents, crash recovery, cleanup budgets,
  maximum-depth copies and peer denial. All six artifact checksums and isolated
  upgrade/rollback [run 48142541560](https://github.com/mehrnet/t4panel/actions/runs/48142541560)
  passed. Its agent archive SHA-256 is
  `94f28308febf47a1874ad3963f8f5547cc684137f19bcb9d89db87d85815b481`.
  A temporary Pizza sidecar using this exact binary preserved synthetic test-bot
  file ownership, ACLs and attributes, kept preview read-only, reclaimed an
  abandoned fixture and denied a peer. The real tree, config and existing
  service identities stayed unchanged. This is not a shared-agent rollout or
  a fence for PHP, other agents or external writers. A newer candidate adds
  per-worktree advisory locks shared by cooperating agent processes; it does
  not fence older agents, PHP, cron, external writers or replaced worktrees.
  Exact `71b7e75` full [CI run 48146660097](https://github.com/mehrnet/t4panel/actions/runs/48146660097),
  all six artifact checksums and isolated upgrade/rollback
  [run 48170168504](https://github.com/mehrnet/t4panel/actions/runs/48170168504)
  passed. Its agent archive SHA-256 is
  `85039211abad3a70544b4ca6b8f72c6c295fdb2a1eeda8c89fff492ea0b41540`.
  A temporary Pizza sidecar using that binary verified the lock, staged file
  recovery, metadata preservation and peer denial with synthetic files. The
  real bot tree, config and existing service identities stayed unchanged.
  This candidate remains uninstalled on Pizza.
- [ ] Complete ownership-preserving file and directory copy rollout. Focused
  [run 48121405133](https://github.com/mehrnet/t4panel/actions/runs/48121405133)
  verified an unprivileged denial, a confined `CAP_CHOWN` copy, recursive
  failure cleanup, and a non-writable directory rejection. The agent must have
  write access to the copied root directory to publish it atomically; the
  capability and this copy candidate remain uninstalled.
  The exact `2b7b0f2` candidate subsequently passed full
  [CI run 48122780453](https://github.com/mehrnet/t4panel/actions/runs/48122780453),
  all six artifact checksums and isolated upgrade/rollback
  [run 48128025200](https://github.com/mehrnet/t4panel/actions/runs/48128025200).
  A temporary Pizza sidecar then used only synthetic files owned by the test
  bot's runtime identity to check saves, uploads, nested copies, ownership,
  ACLs, user attributes and cross-bot denial. The actual bot tree, config and
  existing service identities were unchanged. The sidecar was removed; this
  did not upgrade the shared agent or coordinate external writers.
- [x] Add a read-only Git history candidate for the two test bots, with a
  bot-scoped agent route, a capability-limited socket service and a workspace
  dialog. Full [CI run 47759519779](https://github.com/mehrnet/t4panel/actions/runs/47759519779)
  passed for `e87a4e2`, including peer denial, dropped child capabilities,
  bounded concurrency, pagination, mobile rendering and a packaged socket
  rehearsal. All six artifact checksums verified. Its runtime package SHA-256
  is `5ab633e06a4fc6b516bb8c135994a8f7433500ce0f142f146feee0723dfc48bb`.
  Full [CI run 47762756094](https://github.com/mehrnet/t4panel/actions/runs/47762756094)
  passed for `4b4d286` with the later identity and response checks; all six
  artifact checksums verified. Its runtime package SHA-256 is
  `61d32a8d50987840ab87472218b81ae5a4c73d5a275bd36a35fbbf97f6081547`.
  The Debian 12 compatibility job in
  [CI run 47764608409](https://github.com/mehrnet/t4panel/actions/runs/47764608409)
  passed with Pizza's reported Python, Git and systemd versions. That full run
  completed successfully for `c878339`, including the packaged-agent rehearsal;
  all six downloaded artifacts passed their SHA-256 checks.
  Isolated deployment and live activation remain open. See
  [Git history](docs/git-history.md).
- [x] Generalize read-only Git history to explicitly configured tenants. Full
  [CI run 48758921807](https://github.com/mehrnet/t4panel/actions/runs/48758921807)
  passed for `8270d6f`, including a synthetic additional tenant, cross-bot and
  missing-identity checks. Exact installed and candidate agent artifacts passed
  the isolated upgrade/rollback [run 48762401726](https://github.com/mehrnet/t4panel/actions/runs/48762401726).
  The candidate agent and bridge are active on `pizza-next`; the mapping still
  contains only the two approved test bots. Both histories and peer denial
  passed through public HTTPS after the switch. This does not provision tenants
  or add Git write, recovery, or package-update operations.
- [x] Deploy the compatible Git history workspace for any bot without signing
  out locally valid sessions when older agents return 401. Workspace
  [CI run 48759463380](https://github.com/mehrnet/t4panel/actions/runs/48759463380)
  passed for `eb926b3`; Worker version
  `af75dd89-457e-4a6b-9495-6013630c3b77` serves the verified artifact and 59
  current and retained assets.
- [x] Add and deploy owner-visible working-tree changes and a read-only preview
  of a selected file at a commit. Full
  [CI run 48818379911](https://github.com/mehrnet/t4panel/actions/runs/48818379911)
  passed for `f88f945` after an unrelated runner package mirror failure was
  retried. The exact installed `8270d6f` agent and candidate passed
  [upgrade/rollback run 48932328857](https://github.com/mehrnet/t4panel/actions/runs/48932328857).
  Both test bots' history, changes and preview passed locally and via public
  HTTPS, including peer denial, with their indexes unchanged in a read-only
  sidecar. The web artifact passed
  [workspace run 48932336457](https://github.com/mehrnet/t4panel/actions/runs/48932336457)
  and is deployed as Worker version `017a62e6-920b-4949-a8d4-55a6ca97c31a`.
  Preview is limited to 64 KiB of UTF-8 text; ignored files are absent from
  changes, and repositories needing external filters fail closed.
- [x] Let owners load a historical text preview into a clean file editor,
  undo it, and explicitly save with the existing expected-content check.
  Warn before leaving unsaved edits and preserve the editor during session
  expiry. [Workspace CI run 48934225815](https://github.com/mehrnet/t4panel/actions/runs/48934225815)
  passed its build and Chromium checks for `4f911aa`; full
  [CI run 48934225861](https://github.com/mehrnet/t4panel/actions/runs/48934225861)
  subsequently passed. Worker version
  `97f978f9-d5b7-42d2-8bf4-fcbcf745875e` serves the verified artifact.
  This is not a full backup, atomic restore or durable unsaved draft.
- [ ] Add recoverable snapshots, followed by
  authenticated Git Smart HTTPS. Define conflict handling, access controls and
  safe behavior for uncommitted edits before enabling pushes.
  The deployed read-only views do not create snapshots, restore files or
  modify the Git index. Git status blocks child processes and fails closed on
  warnings, since repository filters can otherwise execute commands.
- [ ] Implement pinned upstream package imports and a reviewed three-way
  merge. Provide a pre-change recovery point and handle interrupted updates.

**Exit gate:** a pilot owner can safely edit and recover a file in the live
tree; public paths, Git metadata, secrets and peer trees remain protected.

## 3. Database, backup and package migration

- [x] Implement pilot table browsing, inline cell updates, scoped query
  execution, transactional row operations and batch deletion. SQL writes need
  confirmation and the bot's database privileges.
- [x] Implement bounded single-InnoDB-table export and verified row import
  preview. These exclude other tables and database objects, are not a full
  database or bot backup, and do not run arbitrary uploaded SQL.
- [x] Test the database operations against a disposable MariaDB instance,
  including restricted metadata access and schema mismatch handling.
- [x] Reject duplicate schema or database-account assignments on the same
  configured socket. Full run
  [46624012160](https://github.com/mehrnet/t4panel/actions/runs/46624012160)
  passed for `7574a34de80a0655242a450ce44d10ffb82d242a`, including packaged
  agent cross-schema denial with two restricted MariaDB users. All five
  downloaded checksums verified; agent archive SHA-256:
  `4544b55eedb4e3b96620bebdfbcb12f087204d64cb0c3128eb73b21bd0ef6e71`.
  That candidate's literal socket checks did not detect aliases or prove
  grant isolation.
- [x] Reject existing socket symlink aliases for conflicting bindings. Full run
  [46625875134](https://github.com/mehrnet/t4panel/actions/runs/46625875134)
  passed for `e3f2efd09db52f7440ad3b63b8c38d74e5e92a0a`; all five downloaded
  checksums verified. Agent archive SHA-256:
  `51df45e290a7bf52954f1d5f892f8311646bcd828e11c659d2f0547516dbd237`.
  Different sockets may still reach the same server and paths can change;
  actual server identity and restricted grants must be verified separately.
- [ ] Provision and verify independent, exactly scoped panel and runtime database
  accounts for each bot; safely rebind the test bot only after testing account
  dependencies and rollback in isolation. Inspect inherited, global, wildcard,
  role and PUBLIC grants, and account for definer objects and direct clients.
  A new candidate checks the panel account's grants per connection and fails
  closed on unsafe forms; focused
  [run 48057239756](https://github.com/mehrnet/t4panel/actions/runs/48057239756)
  checked foreign, wildcard, global, role and PUBLIC grants and denied writes.
  It is not installed and does not change PHP access.
- [ ] Rehearse the fixed test-pilot FPM cache helper with PHP 8.2 and 8.5,
  verify the exact package, and establish an independently recoverable config
  switch. The helper is an uninstalled candidate and does not fence writers,
  change credentials or establish that previous requests have drained.
- [x] Preview the staged runtime credential against the test bot's selected
  PHP without writing its configuration. The exact `37ec377` runtime from
  [CI run 48091979133](https://github.com/mehrnet/t4panel/actions/runs/48091979133)
  passed checksums and isolated upgrade/rollback
  [run 48096706425](https://github.com/mehrnet/t4panel/actions/runs/48096706425).
  On 2026-12-08, the read-only preview passed with PHP 8.5.13; the config and
  observed service identities were unchanged, and no Telegram call occurred.
  The staged accounts remain unattached and old broad grants remain active.
- [x] Verify the prepared runtime account through the test bot's selected
  PHP-FPM pool. Exact `f844b6e` full
  [CI run 48183341669](https://github.com/mehrnet/t4panel/actions/runs/48183341669)
  and isolated upgrade/rollback
  [run 48187334231](https://github.com/mehrnet/t4panel/actions/runs/48187334231)
  passed. On 2026-12-08, the read-only Pizza probe connected through PHP
  8.5.13 without changing the live config, staged credentials or observed
  service identities. It did not attach the account or contact Telegram.
- [x] Capture a protected point-in-time config preimage for `8863203143` and
  reconstruct and verify a private copy without activating it. Exact `26dc920`
  full [CI run 48187237278](https://github.com/mehrnet/t4panel/actions/runs/48187237278)
  and isolated upgrade/rollback
  [run 48190988269](https://github.com/mehrnet/t4panel/actions/runs/48190988269)
  passed. On 2026-12-08, the root-only snapshot and staged copy matched the
  live config and its ownership, mode, timestamp and ACL; the live config and
  observed service identities remained unchanged. This is not a full bot
  backup, a writer fence or a credential switch, and can become stale.
- [x] Rehearse Linux file leases and protected directory permissions on
  synthetic files only. Focused
  [run 48191866737](https://github.com/mehrnet/t4panel/actions/runs/48191866737)
  detected existing and competing opens, denied an unprivileged rename, and
  observed a root replacement while the old inode remained leased. This does
  not fence the directory or any database, webhook or cron writer on Pizza.
- [ ] Integrate and rehearse a crash-recoverable bot-scoped writer fence and
  config replacement before rebinding the pilot. The private reconstruction
  candidate can resume an empty or intact interrupted stage, but refuses
  modified or unfamiliar files and never activates the config.
  Exact `2d1d4b3` full [CI run 48191866928](https://github.com/mehrnet/t4panel/actions/runs/48191866928)
  and isolated upgrade/rollback [run 48196191778](https://github.com/mehrnet/t4panel/actions/runs/48196191778)
  passed. Its retry verified the existing private snapshot for `8863203143` on
  Pizza without changing the snapshot, live config, staged credentials or
  observed service identities. It did not activate or switch credentials.
- [ ] Integrate the dedicated account and table-read fences with verified
  runtime credential attachment and a complete source ownership handoff.
  The offline candidate locks and drains bot-specific panel/runtime accounts,
  journals interruptions, pins the MariaDB process and holds the current
  tables under a read lock during coordinated capture. It also checks for
  unfinished tagged administrative commands after coordinator death. In
  isolated [account tests](https://github.com/mehrnet/t4panel/actions/runs/48965527073)
  and a [real-agent recovery rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48965527095),
  peer access continued, a direct writer waited, and a lost read lock aborted
  capture. It is not installed or exposed as a live command, and cannot
  establish that all database accounts, privileged writers, DDL, files or
  Telegram are fenced. A read-only check found each test bot's current panel
  account scoped to its database; a registry-bound candidate can accommodate
  their existing names after verifying the running agent and socket. A
  read-only inspection of `8863203143` found a distinct, scoped runtime
  account in its literal PHP config, and the installed agent reported the
  expected dynamic worktree configuration. The runtime binding candidate
  passed an [isolated agent/MariaDB rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48967798979),
  including config replacement and peer access; it does not prove that PHP-FPM
  or all code uses that config. The second bot's package uses environment
  lookups; its configured runtime account authenticated with exactly scoped
  grants in a separate read-only inspection. The guarded binding does not yet
  support that environment setup or prove what its PHP and CLI processes use.
  A separate [closed-recovery rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48968359814)
  captured the database, inbox, session and synthetic closed Telegram state
  together and prepared an isolated target while a peer remained available.
  The exact `e4e007e` offline artifact from [full CI](https://github.com/mehrnet/t4panel/actions/runs/48968608992)
  confirmed the first test bot's runtime config, panel registry, scoped grants,
  and the agent's worktree, journal and database socket on `pizza-next`.
  No credentials were changed or locked on the live zone.
  See [database account fences](docs/database-account-fence.md).
- [x] Prepare distinct test-bot panel and runtime credentials from a protected
  registry without attaching them or changing old accounts. Focused
  [run 48059806955](https://github.com/mehrnet/t4panel/actions/runs/48059806955)
  exercised exact-schema grants, public-grant rejection, interrupted preparation,
  peer writes, panel rebind and rollback with disposable MariaDB. It also checked
  that the newly generated plaintext passwords were absent from the query log.
  The helper and grant guard are uninstalled; real server identity, runtime
  configuration rebind, old credential consumers and live rollback remain open.
- [x] Prepare an unattached scoped runtime database account for test bot
  `8863203143` on Pizza. On 2026-12-08 the exact `910421f` runtime artifact
  from [CI run 48067361903](https://github.com/mehrnet/t4panel/actions/runs/48067361903)
  passed preflight and staged the account. The PHP config, both existing
  accounts' grants, and agent, PHP and webhook PIDs stayed unchanged; no
  Telegram API call occurred. The root-only record remains in the vault. The
  new account is not attached, so the existing broad privileges remain active.
- [x] Prepare a separate unattached scoped panel database account for the same
  test bot. The exact `61a63ea` runtime artifact from successful
  [CI run 48072493924](https://github.com/mehrnet/t4panel/actions/runs/48072493924)
  passed preflight, exact-grant verification and isolated upgrade/rollback
  [run 48076331570](https://github.com/mehrnet/t4panel/actions/runs/48076331570).
  The earlier staged runtime record, bot config, old grants and running agent,
  PHP and webhook processes were unchanged. No Telegram API call occurred.
  Both new accounts remain unattached; old broad privileges are still active.
- [x] Verify both prepared accounts against the live test-bot binding, then
  exercise the panel credential with a temporary read-only agent. The exact
  [CI run 48077474653](https://github.com/mehrnet/t4panel/actions/runs/48077474653)
  artifact, tested for upgrade/rollback in
  [run 48082783177](https://github.com/mehrnet/t4panel/actions/runs/48082783177),
  checked database listing, search, schema metadata, authentication and
  cross-bot denial. The old agent and test-bot PHP and webhook processes
  stayed unchanged. Neither prepared account is attached to the live agent.
- [x] Rehearse a synthetic runtime credential change through a real PHP-FPM
  pool and its matching CLI. Focused
  [run 48061568263](https://github.com/mehrnet/t4panel/actions/runs/48061568263)
  checked revoked credentials, a fresh runtime account, rollback and an active
  peer using disposable MariaDB. This test does not update a real bot's PHP
  configuration, prove the old workers drained, or contact Telegram.
- [x] Rehearse a PHP config credential replacement with OPcache enabled on
  PHP 8.2 and 8.5. [Run 48070121197](https://github.com/mehrnet/t4panel/actions/runs/48070121197)
  exercised tokenized field replacement, a targeted invalidation in the same
  FPM pool and rollback with synthetic credentials. A previous run observed a
  stale cached config after a rapid replacement. On 2026-12-08, a temporary
  local probe of the running `8863203143` FPM worker reported PHP 8.5 with
  OPcache disabled; it contacted no Telegram API, left the service PID intact
  and removed the probe. These are point-in-time observations, not a deployed
  cache-control endpoint or a safe live switch.
- [x] Allow an explicitly scoped list of writable bot databases while retaining
  bot-scoped sessions and distinct database grants. Full
  [CI run 47869484990](https://github.com/mehrnet/t4panel/actions/runs/47869484990)
  passed for `516c4ce`, including two real restricted MariaDB users and the
  packaged agent; all six downloaded artifacts passed their SHA-256 checks.
  This candidate is not installed on a live zone.
- [x] Add an opt-in protected database registry that updates without restarting
  the shared agent. Full [CI run 47873616592](https://github.com/mehrnet/t4panel/actions/runs/47873616592)
  passed for `b28d2a0`, including permission changes, concurrent writes,
  peer isolation and the packaged agent; all six artifacts passed checksum
  verification. This registry is not enabled on a live zone.
- [x] Add a root-only compare-and-swap writer for the two approved pilot bots,
  plus explicit fresh registry provisioning. Full
  [CI run 47873730999](https://github.com/mehrnet/t4panel/actions/runs/47873730999)
  passed for `8ad0a48` and full [run 47874413009](https://github.com/mehrnet/t4panel/actions/runs/47874413009)
  passed for `f333c5d`; all six artifacts from each run passed checksum
  verification. These candidates are not installed or tied to tenant creation.
- [x] Pin a newly provisioned registry's serialization lock to its protected
  device and inode. Focused [CI run 47878992458](https://github.com/mehrnet/t4panel/actions/runs/47878992458)
  passed for `3304b46`, including replaced and unsafe lock state. This does
  not enable live provisioning.
- [x] Add opt-in per-bot mutation-lock seals and require them for the dynamic
  registry and pilot writer. Focused [CI run 47880344936](https://github.com/mehrnet/t4panel/actions/runs/47880344936)
  passed for `0b68e3c`, including replaced lock rejection through the agent
  and writer while a peer remained writable. This does not fence direct
  database clients or establish a cross-zone ownership handoff.
- [x] Add explicit, identity-checked adoption of an existing test-bot lock.
  Focused [CI run 47886888800](https://github.com/mehrnet/t4panel/actions/runs/47886888800)
  passed for `5ca74cb`: it rejected active lock holders, unsafe or replaced
  locks and incomplete seals, then adopted a peer's lock while a synthetic
  agent and MariaDB served the first bot. This is not a live rollout: the
  expected identity requires independent verification and the agent's sealed
  mode still applies to every bot it serves. Direct writers, PHP and cron are
  not covered by this lock alone.
- [ ] Automate bot database provisioning, verify exact server identity and
  schema-scoped grants, and coordinate mutation locks and recovery before
  enabling the registry on an isolated zone or widening the pilot.
- [ ] Complete the database-management contract and UI for supported schema,
  row and query operations. Address timeouts, large tables, constraints,
  triggers and engine limitations without misrepresenting unknown outcomes.
  In particular, a timed-out write may still finish after its HTTP response;
  persist and expose its eventual outcome before offering automatic retries.
  An opt-in tracked SQL query, inline-cell and batch-delete candidate reserves
  an operation ID and records conservative outcomes; see
  [tracked writes](docs/tracked-sql-writes.md). The journal is now active on
  the two-test-bot zone; other mutation endpoints, journal migration, retention
  and customer-zone activation remain open.
- [x] Enable the verified write journal for the two test bots on `pizza-next`.
  [Rehearsal 48970452160](https://github.com/mehrnet/t4panel/actions/runs/48970452160)
  used the installed agent and disposable MariaDB to test a timed-out write's
  drain, a pre-exposure rollback, saved operation results and an unaffected
  peer. The live switch retained the running scheduler, receiver and router;
  owner sessions and cross-bot denial passed. Each bot completed a zero-row
  tracked write and a duplicate returned the recorded result. The 512-record
  per-bot quota and live transfer/backup remain unresolved.
- [x] Show the last observed tracked-write history count in the database and
  recovery views, with a near-limit warning and refresh after write attempts.
  [Workspace CI 48973208453](https://github.com/mehrnet/t4panel/actions/runs/48973208453)
  exercised full capacity, a mobile header and account-switch races for
  `a63689e`; the verified static Worker is deployed. The history endpoint is
  an observation rather than an atomic quota reservation, and archival and
  retention still need a separate design.
- [ ] Integrate fresh live write-journal evidence with a complete bot backup
  and safe restore protocol. A test-bot-only, point-in-time snapshot candidate
  holds that bot's sealed agent mutation lock while the shared agent runs.
  The isolated [real-agent rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48974094466)
  tested peer writes, unconfirmed outcomes, tampering, an agent restart and
  an ambiguous failure after publication. Its command passed the later
  [focused run](https://github.com/mehrnet/t4panel/actions/runs/48974368198).
  The standalone observation has not been used on the live zone. It does not fence PHP, cron or
  direct database writers, prove freshness after release, or authorize a
  restore or zone handoff; journal retention and cross-zone transfer remain open.
- [x] Include the retained write journal in a cold backup of each authorized
  test bot. [Exact installed-agent rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48975727720)
  and the [contained verifier](https://github.com/mehrnet/t4panel/actions/runs/48975301051)
  exercised interruption, peer isolation, encrypted sets and synthetic
  restoration. On `pizza-next` both bots were captured separately, resumed,
  and their encrypted copies were independently reopened and restored in a
  constrained container. Their Git histories, 29 and 72 database tables, inboxes
  and retained journal outcomes verified. The copies are point-in-time, omit
  Telegram and session state, and do not establish safe live restore or handoff.
  See [test-bot backups](docs/test-bot-backups.md).
- [x] Capture the enrolled session cutoff and latest issuance with each
  authorized test-bot backup while the session lock and seal are checked.
  The [exact-agent rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48977360963)
  and [contained verifier](https://github.com/mehrnet/t4panel/actions/runs/48977361113)
  tested blocked revocation, altered state, replaced locks, encryption and
  synthetic restoration. Both live test bots were captured separately and
  their encrypted copies were reopened and restored in isolated containers.
  These observations can become stale, omit Telegram-local state and do not
  implement a safe session restore, ownership handoff or customer backup.
- [x] Add an uninstalled, test-bot-only session merge from an authenticated
  backup behind a verified target access gate. The
  [exact installed-agent rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48978676109)
  exercised interruption and retry, newer target state, changed input, a
  replaced lock and an available peer. The checksum-verified `20d882f` tools
  authenticated both existing test-bot session observations on `pizza-next`
  read-only. No state was merged and no gate was enabled there. The command
  verifies the session receipt rather than the entire backup, never activates
  a target, and cannot prove that the source snapshot is fresh or complete.
- [x] Implement and rehearse a bot-scoped live journal import with a pinned
  compatible agent and an independent startup guard. Focused
  [run 48983148287](https://github.com/mehrnet/t4panel/actions/runs/48983148287)
  exercised interruption, peer access, unsafe startup state and reconstruction
  after a reboot. The exact installed and candidate binaries passed
  [upgrade and rollback rehearsal 48983227957](https://github.com/mehrnet/t4panel/actions/runs/48983227957).
  The candidate release is staged on `pizza-next` but is not active there.
  See [live journal imports](docs/live-journal-import.md).
- [x] Add an offline rollback inspection that holds both test-bot control and
  mutation locks and the journal lock while rejecting incomplete or unfamiliar
  journal files. [Run 48983822555](https://github.com/mehrnet/t4panel/actions/runs/48983822555)
  and [exact-binary run 48984031178](https://github.com/mehrnet/t4panel/actions/runs/48984031178)
  exercised it with real agents. The inspection is valid only while its locks
  remain held; it is not itself a switch or recovery procedure. A separate
  [focused run](https://github.com/mehrnet/t4panel/actions/runs/48984300469)
  exercised the guarded switch coordinator with systemd and an injected
  installation failure. [Run 48984860709](https://github.com/mehrnet/t4panel/actions/runs/48984860709)
  also killed the coordinator mid-switch and recovered the baseline;
  [run 48985275455](https://github.com/mehrnet/t4panel/actions/runs/48985275455)
  checked seven interruption boundaries. Its test driver is not a live
  deployment driver.
- [x] Package a dedicated two-test-bot deployment driver and rehearse its
  durable recovery with the exact installed and candidate binaries on
  disposable systemd in [run 48988724803](https://github.com/mehrnet/t4panel/actions/runs/48988724803).
  The checksum-verified driver preflighted and switched `pizza-next` to
  `819fc2e` with the startup guard on 2026-12-12. Its settled recovery check,
  preserved sessions and journals, owner access and peer denial passed; both
  bots reported healthy PHP, schedulers and webhooks with zero pending updates.
  Scheduler, update receiver, Caddy and MariaDB PIDs did not change. Actual
  live interruption recovery, imports and a complete handoff remain untested.
- [ ] Integrate guarded agent deployment and recovery with a fresh, complete
  source fence and target activation. The existing journal importer and
  session merge do not transfer the database, fence all writers, establish
  snapshot freshness or authorize a live migration. Do not enable them on
  `pizza-next` without a complete source fence and target activation protocol.
- [x] Add an opt-in tracked single-row insert/delete candidate for API
  consumers, with explicit confirmation, bot-scoped operation IDs and an
  InnoDB metadata lock. Focused
  [run 48094055733](https://github.com/mehrnet/t4panel/actions/runs/48094055733)
  exercised duplicate requests, stale rows, nontransactional tables,
  interrupted agents, read-only and peer denial, and a concurrent engine
  change against disposable MariaDB for `4c754c1`. The journal was not
  installed at that time; legacy row endpoints remain untracked and trigger side effects
  can extend outside an InnoDB transaction.
- [x] Verify the opt-in tracked query-write candidate against disposable MariaDB,
  a real browser, Debian 12/systemd and the extracted CI package. Full
  [CI run 47805512999](https://github.com/mehrnet/t4panel/actions/runs/47805512999)
  passed for `05c0c2f`; all six downloaded artifacts passed SHA-256 checks.
  The agent archive SHA-256 is
  `915313a807f9ba91377f9d50d4914d05c8287fce9fdd013baafd0d6db90cb95d`.
  This historical run did not activate the feature or complete database-wide
  outcome tracking.
- [x] Extend tracked outcomes to inline cell edits and selected-row batch
  deletes, and retain selected rows when changing table pages. Full
  [CI run 48002209853](https://github.com/mehrnet/t4panel/actions/runs/48002209853)
  passed for `667ca3a9794761f3df564e7fd71423b9e07a8380`, including disposable
  MariaDB, interrupted agents, browser recovery and the packaged agent. All
  six artifact checksums verified; the agent archive SHA-256 is
  `9e53a82881452ea27b15b8b987b4ad757913f2db0d217451b6e5af1c08edf147`.
  This was source integration only; the journal was not installed at that time.
- [x] Extend the opt-in write journal to single-table imports and recover
  lost responses in the browser. The focused multi-bot database and Chromium
  jobs in [CI run 48016778468](https://github.com/mehrnet/t4panel/actions/runs/48016778468)
  passed for `a2ddbea`, including duplicate requests, interrupted agents,
  owner isolation, unavailable capability checks and bounded uploads. The
  journal was uninstalled at that time. Full [CI run 48017185227](https://github.com/mehrnet/t4panel/actions/runs/48017185227)
  passed for `fcc35dc` and all six artifact checksums verified.
- [x] Limit simultaneous import uploads per bot as well as across the zone.
  Full [CI run 48024537359](https://github.com/mehrnet/t4panel/actions/runs/48024537359)
  passed for `6a667fa`, including a slow-upload peer check. All six artifact
  checksums verified; database execution capacity remains shared.
- [x] Avoid repeated full-directory quota scans for a bot's journal writes.
  Full [CI run 48026520856](https://github.com/mehrnet/t4panel/actions/runs/48026520856)
  passed for `4bcfdcd`; all six artifact checksums verified. With 50,000
  synthetic peer files, that runner measured a 29.4 ms cold reservation,
  0.36 ms warm median and 0.49 ms warm p95. This is not a production benchmark.
  History discovery and the first scan remain dependent on directory size.
- [x] Add an authenticated, resumable offline transfer candidate for retained
  SQL write records. The focused [run 48031637792](https://github.com/mehrnet/t4panel/actions/runs/48031637792)
  passed interruption, authentication and known-service checks for `1b029d7`;
  the real-agent and disposable MariaDB step in
  [run 48030465677](https://github.com/mehrnet/t4panel/actions/runs/48030465677)
  also passed after an abrupt import-process exit. These are isolated tests; the
  helper remains uninstalled, and the latter full run was cancelled after the
  focused step. Do not stop Pizza's shared agent to use it. A per-bot live
  transfer, independent start fence and proof of source freshness remain open.
- [x] Let owners discover their bot's retained write operation IDs on the zone
  and recover results from another browser. Full
  [CI run 48007573640](https://github.com/mehrnet/t4panel/actions/runs/48007573640)
  passed for `ea48630a6a42255ddfe81151e2d61beadf98f3b0`, including bot-scoped
  authorization, MariaDB, browser recovery and packaged-agent checks. All six
  artifact checksums verified; the agent archive SHA-256 is
  `517bfea4731787bf8d6c072f8c626de8ecbee3bc68824ea30cff961e9eab3c08`.
  The list is an observation of the original journal, not proof that absent
  operations never ran. Journal capacity, migration and live activation remain open.
- [x] Warn that network, timeout and server failures can leave database writes
  with an unknown outcome across query, inline cell, row and import controls.
  Full CI run [46816292871](https://github.com/mehrnet/t4panel/actions/runs/46816292871)
  passed for `4e6aff2`; all six downloaded artifacts passed their SHA-256
  checks. The web artifact was deployed as Worker version
  `8267fd5f-a193-4901-bd7a-a4521767ea5c`; the live index, test-bot database
  route and referenced assets matched the artifact. Durable result tracking
  remains open.
- [x] Bound SQL-query and row-write browser requests and warn on a disconnected
  write. Full CI run [46817305180](https://github.com/mehrnet/t4panel/actions/runs/46817305180)
  passed for `0dbd74c`; all six downloaded artifacts passed their SHA-256 checks.
  The web artifact was deployed as Worker version
  `d5971ded-d49f-4a08-9c4e-a3053f9d42d6`; its index, test-bot database route
  and referenced assets matched the artifact.
- [x] Authenticate a database object inventory and exact per-table row counts
  in test-bot backup sets, and compare them during contained restore. The
  packaged backup and verifier from `572a3e3` passed the exact installed-agent
  [backup rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48992211374)
  and [contained-verifier rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48992211397).
  Both test bots were captured separately on `pizza-next`, resumed, and their
  original and encrypted reopened sets passed isolated restores. Off-zone
  ciphertext copies matched by checksum. The [database-lock test](https://github.com/mehrnet/t4panel/actions/runs/48992367671)
  also checked changes, unsupported table types and lost rows. A sequence
  advanced despite a read lock in [a separate diagnostic](https://github.com/mehrnet/t4panel/actions/runs/48991581974),
  so the candidate rejects sequences. Counts and names do not prove row
  contents or object definitions, and the snapshots remain point-in-time.
- [ ] Implement a full bot backup containing the working tree, Git history,
  required private files, SQL and a manifest. Bound resources, authenticate
  downloads, expire temporary artifacts and record audit events.
  The existing authenticated test-bot sets can now be encrypted to an off-zone
  age recipient and recovered into private staging. [CI run 48939882650](https://github.com/mehrnet/t4panel/actions/runs/48939882650)
  passed for `e2d28cc`, including Git/SQL recovery and malformed, forged and
  wrong-key input. The verified artifact sealed and unsealed both existing
  test sets on `pizza-next`; isolated containers restored their 29 and 72
  tables and Git history. Encrypted copies and the separate age identity were
  checksum-verified off-zone; temporary unsealed copies and the zone identity
  were removed. The original plaintext sets remain, and the old captures omit
  Telegram state and are not usable for live rollback. See
  [encrypted test backups](docs/encrypted-test-backups.md).
  A contained test-bot verifier passed synthetic restore and sandbox checks in
  [run 48764942947](https://github.com/mehrnet/t4panel/actions/runs/48764942947)
  for `b2e5fe3`; the checksum-verified image then restored both existing test
  backups on `pizza-next` with 29 and 72 tables and intact Git history. It
  gives the verifier only the selected backup and key, private scratch, no
  network or Linux capabilities, a read-only root filesystem and bounded CPU,
  memory, process count and time. The older verifier executes Git and SQL with
  host-root privileges and should be used only on disposable infrastructure.
  The newer `9872cb0` candidate uses container-local tmpfs charged to a 1 GiB
  no-swap memory limit instead of writable host scratch. Packaged-launcher,
  synthetic restore, concurrent-run rejection and killed-launcher recovery
  passed in [run 48806723838](https://github.com/mehrnet/t4panel/actions/runs/48806723838).
  Both test backups restored again on `pizza-next`; a live-zone probe confirmed
  the memory and swap limits. Container isolation still shares the host kernel,
  larger backups can exceed the memory limit, and older tools do not take the
  new global lock. These old sets are not fresh or suitable for activation.
  The `4365c2b` verifier passes the authentication key through stdin instead of
  mounting it into the container. Packaged checks passed in
  [run 48808631634](https://github.com/mehrnet/t4panel/actions/runs/48808631634),
  and both test sets restored again on `pizza-next`. The `f5de049` verifier
  additionally prevents unprivileged child processes from inspecting the
  key-holding process. Packaged [run 48809947597](https://github.com/mehrnet/t4panel/actions/runs/48809947597)
  tested that boundary, and both test backups restored again on `pizza-next`.
  The key still exists in the verifier's own memory and the container shares
  the host kernel; this is not protection from a compromised verifier or host.
  The test-bot-only stopped backup now records the database default charset,
  collation and base-table count with the authenticated worktree, SQL and
  durable inbox. Owner-facing backup and restoration, a write-aware recovery
  protocol, Telegram-local state and external writer fencing remain open.
  An uninstalled preparation candidate assembles an authenticated recovery set
  into a private workspace with the worktree, SQL snapshot, update inbox and
  write outcomes. Focused [CI run 48196293817](https://github.com/mehrnet/t4panel/actions/runs/48196293817)
  exercised interruption, tampering and restoration to disposable MariaDB.
  The candidate does not import a live database, deploy files, include
  Telegram local-server state, authorize activation or provide an owner backup.
  A newer backup manifest records source UID/GID, full mode and bounded
  extended attributes, including ACLs; focused
  [CI run 48197488044](https://github.com/mehrnet/t4panel/actions/runs/48197488044)
  tested capture and older-format reading. It does not apply or remap those
  identities or attributes to the target; version-1 archives lack that data.
  An uninstalled mapped-workspace candidate now validates explicit non-root
  UID/GID mappings, translates POSIX ACL principals, and applies the metadata
  to a separately restored private copy. Focused
  [CI run 48237684297](https://github.com/mehrnet/t4panel/actions/runs/48237684297)
  exercised authenticated verification, interrupted preparation, retries and
  conflicting mappings. It does not prove that the target accounts belong to
  the bot, import SQL, deploy files, or establish a safe Telegram handoff.
  The optional target check observes the dedicated `t4b<botId>` account and
  group and restricts mapped owners and ACL principals. Focused
  [CI run 48240448819](https://github.com/mehrnet/t4panel/actions/runs/48240448819)
  exercised real disposable accounts, shared-group rejection and the recovery
  CLI. This point-in-time check does not attest the running PHP or scheduler,
  ensure the observation remains current, or authorize activation.
  Explicit owner consolidation is opt-in. Focused
  [CI run 48241741207](https://github.com/mehrnet/t4panel/actions/runs/48241741207)
  exercised equivalent and conflicting access ACLs on disposable files;
  merged named default ACL principals remain unsupported. Three sampled paths
  in the test bot have mixed legacy owners and named access ACLs; this is not
  a whole-tree access audit or authorization to change the live bot.
  An uninstalled package candidate can bind a private mapped recovery set and
  a separately authenticated local Telegram state archive to the same bot,
  operation, zones and epoch. It does not prove simultaneous capture, closure,
  source drain or safe activation. A separate complete-package target check
  observes the mapped tenant account without attesting running services.
  The isolated rehearsal must pass before use.
  A coordinated capture candidate checks the recorded Telegram closure and
  includes its state while cooperating recovery locks are held. It does not
  exclude other API callers or direct writers and is not installed on a zone.
  Focused [CI run 48246989611](https://github.com/mehrnet/t4panel/actions/runs/48246989611)
  exercised synthetic coordinated capture, encrypted transfer and private
  target restoration. Its pinned-mTLS transport publishes only a verified set;
  [CI run 48246989892](https://github.com/mehrnet/t4panel/actions/runs/48246989892)
  tested peer and identity rejection, altered data, process crashes and retries.
  Focused [CI run 48248270986](https://github.com/mehrnet/t4panel/actions/runs/48248270986)
  restored a synthetic closed set after an interrupted transfer between two
  containers with separate MariaDB servers and filesystems. It did not use a
  real Telegram server or establish a production source fence. A separate CI
  job repeats the two-zone rehearsal against the exact packaged runtime and
  offline backup artifacts.
- [x] Add an authenticated offline recovery set that couples a backup to
  retained SQL-write outcomes for the same bot and transfer operation. Focused
  [CI run 48034520902](https://github.com/mehrnet/t4panel/actions/runs/48034520902)
  passed for `13b03b2`, including interrupted mutual-TLS transfer, replay,
  tampering, peer isolation and a disposable MariaDB restore. This uninstalled
  candidate does not prove source drain, snapshot freshness or safe activation.
  [Focused run 48034900493](https://github.com/mehrnet/t4panel/actions/runs/48034900493)
  also used a real agent on separate disposable databases and confirmed a
  completed write is not applied twice after the paired restore.
- [x] Rehearse one offline source capture while holding the journal lock across
  both the database dump and worktree archive. Focused
  [CI run 48037606688](https://github.com/mehrnet/t4panel/actions/runs/48037606688)
  passed for `f999157`, including a running agent that held the journal lock,
  a real MariaDB restore and a duplicate-write retry. This only fences agents
  that open the journal; PHP, cron and external writers remain outside the lock.
  Full [CI run 48037897893](https://github.com/mehrnet/t4panel/actions/runs/48037897893)
  passed for `e011256`, including packaged tools; all six artifact checksums
  verified. [Upgrade rehearsal 48041936658](https://github.com/mehrnet/t4panel/actions/runs/48041936658)
  passed for the exact `5ce5db4` and `e011256` agents.
- [x] Rehearse paired capture and restore across two independent,
  network-isolated containers with separate MariaDB instances. Focused
  [CI run 48042187293](https://github.com/mehrnet/t4panel/actions/runs/48042187293)
  passed for `52e4b0e`, including a dropped connection after backup storage,
  retry, Git and private-file recovery, retained outcomes and peer isolation.
  This synthetic fixture does not establish real Telegram ownership or drain.
- [x] Rehearse a bot-fenced capture while the shared agent remains active.
  Focused [CI run 48044417268](https://github.com/mehrnet/t4panel/actions/runs/48044417268)
  passed for `627db6a` with real systemd, agent and disposable MariaDB: the
  target's agent write was blocked during capture, a peer write completed,
  and a restarted agent invalidated its previous process identity. The
  focused [run 48045479576](https://github.com/mehrnet/t4panel/actions/runs/48045479576)
  additionally rejected capture while a real MariaDB write held the fence and
  rejected replacement of the fence directory during capture. The
  operator-provided binary hash is an assertion, and the fence does not cover
  PHP, cron, direct writers or Telegram. The candidate is not installed.
- [x] Coordinate a prepared, stopped test-bot capture with its lifecycle,
  scheduler/PHP, intake and agent mutation locks while a peer continues. The
  focused [run 48047331102](https://github.com/mehrnet/t4panel/actions/runs/48047331102)
  passed for `1dc842f` with systemd, a real agent and disposable MariaDB,
  including changed source fences and peer writes. Focused
  [run 48048394326](https://github.com/mehrnet/t4panel/actions/runs/48048394326)
  also exercised the command and replacement of a held scheduler lock. This is an uninstalled
  candidate; direct writers, legacy workers, Telegram ownership, full source
  completeness and safe activation remain unverified.
- [x] Capture the durable update inbox alongside the coordinated recovery
  pair while holding the bot's dispatcher and intake locks. Focused
  [run 48050550988](https://github.com/mehrnet/t4panel/actions/runs/48050550988)
  passed for `28461c6`, including queued and uncertain synthetic updates,
  retained completion, tampering, interruption and peer availability. The
  authenticated local set does not include Telegram's local-server state,
  prove source drain or authorize activation.
- [x] Add an uninstalled, bounded mTLS transport for the recovery and inbox
  set. Focused [run 48052497765](https://github.com/mehrnet/t4panel/actions/runs/48052497765)
  passed for `ea8bf5b`, including four receiver crash boundaries, idempotent
  retry, conflict and peer checks. Focused
  [run 48052632830](https://github.com/mehrnet/t4panel/actions/runs/48052632830)
  transferred a freshly captured agent/MariaDB set. Real-zone networking, integrated restore,
  local Telegram state and activation remain unverified.
- [x] Rehearse restoring a captured and transferred recovery set into separate
  disposable state. Focused [run 48053606379](https://github.com/mehrnet/t4panel/actions/runs/48053606379)
  restored Git history, private files, MariaDB contents, SQL write outcomes and
  queued, completed and uncertain inbox records. The test invokes the existing
  restoration steps separately; it does not automate live restore or prove
  Telegram ownership, source drain, delivery or safe activation.
- [x] Add an offline archive and restore candidate for a previously fenced
  snapshot, and rehearse Git history, private files and a disposable MariaDB
  database. Full CI run
  [46592518757](https://github.com/mehrnet/t4panel/actions/runs/46592518757)
  passed for `6a963e0045ef55471f2c69ba03dfdc818e193bfb`. The x86_64 agent
  archive SHA-256 is
  `ad5ca91ddbb4a934ea026fe0bb1d589db052bb4376667c9f7f9c753c56c40b76`.
  That historical agent artifact did not package the helper or expose it to owners.
  Live fencing, coordinated dump creation, authenticated storage, cleanup and restore
  orchestration remain open.
- [x] Reject nested mount crossings in the offline backup candidate, including
  same-device bind mounts and swaps during archive creation. Full
  [CI run 47762756094](https://github.com/mehrnet/t4panel/actions/runs/47762756094)
  passed for `4b4d286`, including the extracted offline backup package. All six
  artifact checksums verified; the backup package SHA-256 is
  `df497edbc7c7339c7714c072594b1ffd2461d5c160c167c8dbc3b56e07fe6a0f`.
  A coordinated live backup remains open; the snapshot and mount table must
  remain stable.
- [x] Open SQL snapshot inputs without following the final symlink and reject
  hard links, non-regular files and observed changes during hashing. The
  focused backup job in
  [CI run 47762073630](https://github.com/mehrnet/t4panel/actions/runs/47762073630)
  passed for `e1b66e1`; full run 47762756094 repeated the tests from the
  packaged backup. The tests include an inotify-observed symlink swap and
  same-size rewrites. The snapshot parent must still be trusted and fenced.
- [x] Add an offline bounded MariaDB dump helper and rehearse recovery into a
  separate disposable database server. Full run
  [46600271926](https://github.com/mehrnet/t4panel/actions/runs/46600271926)
  passed for `f959f6bbec3a29343235bc46b0a5e9c76a1ee377`; all downloaded
  artifact checksums verified. Fencing database writers, obtaining scoped
  credentials and integrating the helper into authenticated backup jobs remain
  open. See [offline backup candidate](docs/offline-backup-candidate.md).
- [x] Package the offline backup tools separately and test the extracted exact
  artifact against a separate MariaDB server. Full run
  [46613874947](https://github.com/mehrnet/t4panel/actions/runs/46613874947)
  passed for `7a7b2328b0a2576d5596cf556444c4a150cbc1ef`; all downloaded
  checksums verified. The offline archive SHA-256 is
  `a9f19a71c937833bf6f636123a01ee95a12df672da95467eb055af86e5d6dbe4`.
  No live backup or owner endpoint is enabled by this artifact.
- [x] Sync restored SQL, files, metadata and directories before reporting
  success, and report uncertain durability when the final parent sync fails.
  Full CI run [46816835907](https://github.com/mehrnet/t4panel/actions/runs/46816835907)
  passed for `cd6756c503a4a5f06880c7188062808bcbb6ea3f`, including injected
  sync failures and read-only files; all six downloaded artifacts passed their
  checksums. The offline backup archive SHA-256 is
  `b328144768a68be943dff32243df694df4195d504d00eb94c72e481fc67e5aee`.
  This candidate remains offline and does not provide writer fencing.
- [x] Apply the same compressed-archive limit while writing, signing and
  restoring offline backups, rejecting oversized output before publication.
  Full CI run [46818668265](https://github.com/mehrnet/t4panel/actions/runs/46818668265)
  passed for `e20c67a017758d6a775eafb0ae9e50c8ab945d49`; all six downloaded
  artifacts passed checksum verification. The offline backup archive SHA-256 is
  `9ca223ab97ab31663a324b29a184328e1dbc77f3c6ba82c072f6a8c78243ddc0`.
  This candidate remains offline and does not provide writer fencing.
- [x] Add an opt-in per-bot fence for owner file and database mutations and
  exercise it through the packaged agent against disposable MariaDB. Full run
  [46617491165](https://github.com/mehrnet/t4panel/actions/runs/46617491165)
  passed for `93847a3de977cf2b648019a09e63e980c29832fa`; all five downloaded
  artifact checksums verified. The agent archive SHA-256 is
  `3788754285e75aa7d79b70e2a14eb20e82f82d464c51bafc23f24af3a6a2989e`.
  This fence is not enabled on a zone and does not establish a safe live
  snapshot; PHP, cron, direct writers and interrupted database work remain
  separate concerns.
- [x] Retain the owner write fence after an HTTP disconnect or response timeout
  while the agent's database task continues. Full run
  [46619553505](https://github.com/mehrnet/t4panel/actions/runs/46619553505)
  passed for `21bbc3b9a2b611fa5fe8c8d31aa6befe98f99c14`, including an actual
  slow MariaDB write through the extracted packaged agent; all downloaded
  checksums verified. Agent archive SHA-256:
  `75a97f365ef73a0bbabf1020f3bfbfacbca9fe10a4f89ece89ba3537d09fef60`.
  Agent crashes, external writers and eventual-result tracking remain open.
- [x] Preserve the normal operation timeout when the experimental fence is
  disabled. Full run
  [46621980012](https://github.com/mehrnet/t4panel/actions/runs/46621980012)
  passed for `ba2e6931980d56619c05022399c156bb6cda578c`; the extracted
  packaged agent also passed the fenced slow-write rehearsal. All downloaded
  checksums verified; agent archive SHA-256:
  `c3df8cacb2eb8b60fa2a63bc580b0d6bec5bd6bc1bb20dc20544dcde4ad287c1`.
- [x] Restore a full backup into an isolated fresh instance and verify file,
  Git, database and configuration integrity. Full
  [CI run 47868160285](https://github.com/mehrnet/t4panel/actions/runs/47868160285)
  passed for `7afb05b`; all six downloaded artifacts passed their SHA-256
  checks. The separate source and target containers used authenticated transfer
  and independent MariaDB instances. A later focused
  [rehearsal 47875397936](https://github.com/mehrnet/t4panel/actions/runs/47875397936)
  for `13f4603` also ran a restored synthetic PHP-FPM webhook and PHP CLI job.
  [Rehearsal 47877340846](https://github.com/mehrnet/t4panel/actions/runs/47877340846)
  for `49f890d` ran the selected-PHP scheduler runner and managed bootstrap
  under a dedicated synthetic tenant identity, and confirmed stopped lifecycle
  state and legacy scheduler ownership block cron execution. Its container
  disables cgroup tracking; cgroup recovery is exercised separately.
  [Rehearsal 47878326663](https://github.com/mehrnet/t4panel/actions/runs/47878326663)
  for `b148044` additionally checked the tenant's writable working tree and
  denied another synthetic tenant's read and write attempts.
  This does not establish real Telegram ownership, a scheduler handoff, or
  coherent backup of an unfenced live bot; owner-facing live restore remains open.
- [ ] Implement SQL-only owner import with size and content validation,
  isolated staging, preview, explicit confirmation and a restore report.
  Keep trusted whole-bot transfer separate from owner SQL uploads.
- [ ] Implement package compatibility rules, migration notes, dry runs,
  backup-before-upgrade, forced unsafe downgrades and rollback. Test supported
  Mirzabot and Faoxima upgrade and downgrade chains using restored databases.

**Exit gate:** recover a complete bot on a disposable instance and demonstrate
package upgrade plus recovery from a failed schema change.

## 4. Agent-managed runtime and telemetry

- [ ] Implement durable, bot-scoped provisioning, start, stop, rebuild and
  delete commands with idempotency, progress, retries and confirmed results.
- [x] Observe only the legacy test pilot's PHP, webhook and cron processes
  without stopping services. The verified `f8ba5ec` artifact from
  [CI run 48082635270](https://github.com/mehrnet/t4panel/actions/runs/48082635270)
  found no unclassified processes in two point-in-time snapshots on Pizza,
  including one during a cron run. This does not establish a writer fence or
  prevent a new process from starting.
- [x] Generate isolated per-bot PHP-FPM pool candidates for shared
  per-version masters, with a bot-scoped execution/drain bootstrap. Validate
  combined pools and lock/drain behavior in CI:
  [run 46408610097](https://github.com/mehrnet/t4panel/actions/runs/46408610097).
  This generates and validates configuration only; it does not enable pools or
  replace the root reconciler and live service manager below.
- [x] Add a root-only pool staging helper that validates shared master configs,
  serializes writes and restores the previous pool on validation failure. It
  refuses a bot staged under two PHP versions until coordinated switching and
  route handoff exist. Full CI run
  [46412349793](https://github.com/mehrnet/t4panel/actions/runs/46412349793)
  passed, including the FPM parser, staging rollback and agent bundle checks.
  The uploaded GitHub Actions artifact for `5d083f3` has digest
  `9ec45062c81815aa84c321f00566835c585ac189142e406e132edd7ea1c40986`.
- [x] Add a per-version shared PHP-FPM systemd unit candidate. CI verified the
  unit and exercised two tenant pools through one real FPM master, FastCGI
  responses, invalid-reload rejection and graceful reload in full run
  [46430053415](https://github.com/mehrnet/t4panel/actions/runs/46430053415).
  The uploaded GitHub Actions artifact for `6c6461c` has digest
  `569a9a273732c514f8396d159124257d48fdffc6455ba839c18b250a7f4878d8`.
  The unit remains an uninstalled candidate; it does not switch a bot or enable
  routing/scheduling.
- [x] Add the root-only per-bot runtime provisioning helper and disposable CI
  coverage for the bot identity, socket directory, execution lock, idempotence,
  unsafe path rejection and cross-bot denial. Full CI run
  [46434664769](https://github.com/mehrnet/t4panel/actions/runs/46434664769)
  passed. The helper is included in the uploaded agent artifact for commit
  `d44fc8a`, digest
  `sha256:ae5f495548cd4551347632df5be8f9aa97c22fdb610cb5ff96bb5aa8f8059221`.
  It does not change worktree ACLs or activate a pool.
- [x] Add a root-only transaction reconciler for an already-drained bot. It
  switches shared PHP-FPM pools, confirms the target with a bot/version-specific
  FastCGI ping, rolls back failed validation/reload/probe operations, and
  recovers interrupted transactions without reloading a peer bot. GitHub Actions
  exercises only `8863203143` and `8973044179`; it remains uninstalled and
  disconnected from live controls until route, webhook and scheduler draining
  are coordinated by one lifecycle manager. Full CI run
  [46441967205](https://github.com/mehrnet/t4panel/actions/runs/46441967205)
  passed, including the real-FPM switch, peer checks, injected failures,
  interrupted-transaction recovery and artifact listing. The artifact for
  `3358d86` has digest
  `sha256:8605d73a5ec880e96dfa732c9daa79f66582c835ed11174c8c8e28973510ab1d`.
- [ ] Replace the pilot's per-bot systemd services and timers with
  t4panel-wide services. Keep PHP and cron execution isolated per bot and use
  the bot's selected PHP version. Reconcile desired and observed Caddy,
  PHP-FPM, database and local Telegram Bot API state.
- [ ] Complete CLI and FastCGI scheduling, UTC timing, per-job counters and
  logs, manual execution, stop/drain behavior, and restart recovery. Preserve
  the user's no forced timeout requirement for the current pilot unless it is
  deliberately changed.
- [x] Align the roster file size limit with its 2,048-bot entry limit in both
  Rust and Python. Full run
  [46661590346](https://github.com/mehrnet/t4panel/actions/runs/46661590346)
  passed for `6eabe0d1eb3f19efa4567a62e7c478266a028858`, including full-size
  20-digit IDs and revisions. All five downloaded checksums verified; agent
  archive SHA-256:
  `88ecaf328e4e5e45b1f21758153eac9a42f5affc81da9ec6fc02f6e119f51820`.
  The four-worker scheduler's burst queue does not establish
  scheduling throughput or durable execution. The revisions
  map also retains disabled bots, so safe acknowledgment-aware cleanup is
  needed before supporting unlimited tenant turnover.
- [x] Isolate bot-local scheduler state and lock errors from healthy peers,
  reserving capacity for unknown execution ownership. Full run
  [46663459304](https://github.com/mehrnet/t4panel/actions/runs/46663459304)
  passed for `59357cda391160a36d473384be47b0303383c0c0`: a peer cron started
  while another bot's state was invalid, and an unsafe lock did not stop peer
  reporting. All five downloaded checksums verified; agent archive SHA-256:
  `86a97ceb9ada381ecbe1228f01ae6cb1041cc4839c1b06c66d4a8e0e1660d417`.
  This is an isolated rehearsal; global corruption, reboot recovery and
  sustained-capacity behavior remain separate concerns.
- [x] Suppress recurring per-bot scheduler fault logs and rehearse corrupt
  state, unsafe locks and unsafe drain directories without stopping a peer. Full
  run [46666030072](https://github.com/mehrnet/t4panel/actions/runs/46666030072)
  passed for `3c3a32b47e995a3e7291c3fb3223169a404e9344`; all five downloaded
  checksums verified. Agent archive SHA-256:
  `741de5a7226e4119ca346ccf8ef1ab1c15850dd31a021b3161f639d1b8554d89`.
  That candidate retained removed-bot reservations only in memory.
- [x] Checkpoint all tracked bot IDs before dispatch and preserve conservative
  reservations across a scheduler restart. Full run
  [46676351718](https://github.com/mehrnet/t4panel/actions/runs/46676351718)
  passed for `808df874084de2e1dc949f8e727e06a575298858`; it removed a faulted
  bot and a running bot from the roster before restart. All five downloaded
  artifact checksums verified; agent archive SHA-256:
  `e25d98578a061d701661840259636c083f79463f7547ee1a64e714b842c276d7`.
  Removed bots remain reserved until reintroduced. Operator recovery, reboot
  and capacity saturation handling remain open.
- [x] Refuse scheduler startup when its initialized checkpoint is missing;
  require a fresh empty state directory for automatic initialization. Full run
  [46680578093](https://github.com/mehrnet/t4panel/actions/runs/46680578093)
  passed for `8b132665be5703f8799e102b3c3afc72d1d4fbbd`, including a real
  scheduler restart after checkpoint deletion. All five downloaded checksums
  verified; agent archive SHA-256:
  `32a400a0fc3fb5ce5b93f1fb39e091bb8846ee88c838191c46ba7ad52d1e45f2`.
  Complete state-directory loss remains indistinguishable from first install;
  existing state needs an explicit migration and recovery procedure.
- [x] Reconstruct removed checkpointed bots after scheduler restart and retire
  them only after their runner locks are idle. Full run
  [46683052008](https://github.com/mehrnet/t4panel/actions/runs/46683052008)
  passed for `21907b8450d8ab5a419e818f2844d61e8bfdbc3b`; all five downloaded
  checksums verified. Agent archive SHA-256:
  `464ec7d4942752e40dc250e8ecb94eb00615d1090095d8410668607cf7a030c8`.
  Malformed state still requires operator recovery.
- [x] Defer capacity-limited ticks within their UTC minute. Full run
  [46683971722](https://github.com/mehrnet/t4panel/actions/runs/46683971722)
  passed for `66e6f5fd9c389477e77d5d2895f0f63f8cb50475`, including six bots
  with four worker slots. All five downloaded artifact checksums verified;
  agent archive SHA-256:
  `3e8a15ba295a090e646cfc7ef691831449bb3765827bad2f8b47b418f2a1b10c`.
  That candidate held queued ticks in memory and could miss ticks under
  sustained overload; newer recovery work and production load testing follow.
- [x] Rehearse a six-bot capacity burst across a UTC minute boundary with
  measured process concurrency. Full run
  [46686327600](https://github.com/mehrnet/t4panel/actions/runs/46686327600)
  passed for `f52b2d39c7d8a58cc953d09c4970c80a500ed1de`; all five downloaded
  checksums verified. Agent archive SHA-256:
  `19372fc2d7f92d77530a0ed901bea3226f1b3cc76d71ae4d0392165fbf877de1`.
  This small fixture is not a production-scale load test.
- [x] Report waiting ticks and their queued time to the owner workspace. Full
  run [46688009534](https://github.com/mehrnet/t4panel/actions/runs/46688009534)
  passed for `3b67becb72ae55b4b49e3fb268e1c41b7f714851`, including waiting
  telemetry during a real six-bot saturation fixture. All five downloaded
  checksums verified; agent archive SHA-256:
  `69d2eb48b43fa59dc6ad81d0503a428c9132389f448bd3fcfe2963cc6e18b1b0`.
  The web build from full run
  [46694049103](https://github.com/mehrnet/t4panel/actions/runs/46694049103)
  for `aa6ef0432cc7592035dc76f68638f8368dcbdfed` was deployed to the custom
  domain as Worker version `3a880829-ace9-40a1-bb29-1b19a89d9627`; its live
  index and referenced assets matched the downloaded CI artifact. The agent
  candidate has not been deployed.
- [x] Persist capacity-deferred ticks and execution intent before launching
  PHP. Full run
  [46690132986](https://github.com/mehrnet/t4panel/actions/runs/46690132986)
  passed for `f87ecfc60a932ab783b71ab7b5c45486f7fe95c9`, including restart
  with two pending ticks and four surviving runners. All five downloaded
  checksums verified; agent archive SHA-256:
  `3a9e885abb8385b47b8318d0e3ea49b39655081e409eb2424d581ee9067c4486`.
  A GitHub runner took 630 ms for 1,000 sequential durable tick writes; this
  does not measure Pizza. Sustained overload, interrupted launch uncertainty,
  automatic outcome reconciliation and production-scale testing remain open.
- [x] Retain one durable pending tick per bot across sustained saturation and
  count coalesced later ticks. Full run
  [46695215862](https://github.com/mehrnet/t4panel/actions/runs/46695215862)
  passed for `2519d53cc77c726e45042b4fea98fcf87e700aa9`; all five downloaded
  checksums verified. Agent archive SHA-256:
  `883c8cd5cbcfa117b9211dd05fa499ea8da102a7a0aa78d5b97955d17d62ff9e`.
  A coalesced tick is not a separate execution; interrupted side effects and
  production-scale capacity still require explicit handling and testing.
- [x] Reject invalid future-dated pending ticks on scheduler restart. Full run
  [46692647955](https://github.com/mehrnet/t4panel/actions/runs/46692647955)
  passed for `6bdd5f19123175972875e14a618e2f25edeecfe1`; all five downloaded
  checksums verified. Agent archive SHA-256:
  `707ca910442c4a3f3c9cd1ba87a638ac7be768778d5cd65652fd24e5980681a3`.
  This candidate remains uninstalled.
- [x] Preserve the last launch minute across a backward system-clock change
  and reject pending ticks that conflict with prior execution. Full run
  [46693301706](https://github.com/mehrnet/t4panel/actions/runs/46693301706)
  passed for `c223ffcf4a4f1906c282d440cdc252e3ce535b76`; all five downloaded
  checksums verified. Agent archive SHA-256:
  `c76439c2ecef291e8ef07f6c54c7633517beb6234d708f4f6752acf9abd9c889`.
  A system clock rollback was exercised with deterministic unit inputs, not
  by changing a production host clock.
- [x] Scope runtime PHP and scheduler status observations by validated bot ID;
  reject cross-bot scheduler reports and mark missing or stale reports unknown.
  Full CI run [46371392175](https://github.com/mehrnet/t4panel/actions/runs/46371392175)
  passed the Rust checks and packaged-agent verification.
- [x] Rehearse the installed shared-scheduler systemd unit and sandbox, PHP
  version selection, roster toggle and restart containment on an isolated CI
  runner. Full run
  [46578352332](https://github.com/mehrnet/t4panel/actions/runs/46578352332)
  passed for candidate `0894542c5033ca5a5f3aac9b84536d6d63a38393`; the x86_64
  musl agent digest is
  `sha256:a81b101f181fac91cf96acac53110be85461821384aa2095a4309a6196092fa1`.
  Fake PHP wrappers verified selected versions, tenant identity and zero child
  capabilities; no live bot code or Telegram API was used.
- [x] Rehearse legacy-timer handoff and rollback with a running cron on
  isolated infrastructure. Full CI run
  [46588170647](https://github.com/mehrnet/t4panel/actions/runs/46588170647)
  passed for `e1fa36c660c0a96e376414cf13dd385749bfca9b`. It exercised the
  actual legacy unit and runner with a disposable PHP process, a scheduler
  restart during the ownership fence, a held lock during rollback and peer
  roster preservation. The downloaded agent archive SHA-256 is
  `fc828d7206947509eaa5c7de606a4882302d4aa1ed13484b485ea1ca58c5707e`.
  This does not verify a host reboot, actual bot code, or a live cutover. The
  current fixture explicitly controls unit reloads and bypasses the closed
  loaded-unit attestation gate to exercise the remaining handoff mechanics.
- [x] Require explicit shared scheduler ownership before the shared cron can
  run. Verify the legacy runner exits cleanly when the shared scheduler owns
  the bot and its lock is root-only. Full CI run
  [46590521415](https://github.com/mehrnet/t4panel/actions/runs/46590521415)
  passed for `aed1ca82e8d15dfd82ed6fa6cb4d34d41aeb2330`. The downloaded agent
  archive SHA-256 is
  `8208f3f0589ede01f3787d11bdfdfc63d35ecd76605c273205cb681de7f52e08`.
- [ ] Rehearse host reboot and interruption recovery for each handoff stage,
  real cron side effects and capacity saturation on isolated infrastructure.
  Verify the host's exact deployed files and recovery path before any live
  test-bot handoff.
- [x] Guard shared-scheduler enable against active or enabled legacy timers,
  an active legacy cron service and missing, unsafe or busy PHP locks. Serialize
  scheduler control per bot and roll back an unacknowledged roster enable.
  Full CI run [46581871868](https://github.com/mehrnet/t4panel/actions/runs/46581871868)
  passed for `749037a804cccc06e46ee8008f50c2755f0c21bf`. Its agent archive
  SHA-256 is `f554315fb9774078cf3e370bba6124568d7820cb02c4b58b7aba46ca0b8850f7`.
  The legacy-unit checks use synthetic states; this is not a handoff rehearsal.
- [x] Exercise legacy timer/service detection against disposable systemd units,
  and bind scheduler acknowledgments to per-bot roster revisions. Full CI run
  [46584238046](https://github.com/mehrnet/t4panel/actions/runs/46584238046)
  passed for `452097a7e16cab176bfa1c56fb06b8e0647c32a8`; the x86_64 agent
  archive SHA-256 is
  `332dad0908564df662243d9a373dab3107d33b36b30eac02c41eae3c6484379a`.
  This still does not rehearse a legacy timer handoff or rollback.
- [x] Recognize the exact observed `8863203143` timer and service-file profile,
  including its two pinned root-owned drop-ins, while retaining the separate
  fenced-runner and drain checks. The focused jobs in
  [CI run 48010088770](https://github.com/mehrnet/t4panel/actions/runs/48010088770)
  passed for `9bcf487`, including Debian 12 systemd reload, extra-drop-in and
  peer-isolation fixtures. A read-only Pizza check matched the file profile;
  the installed runner did not match the required fenced runner. A subsequent
  isolated test found that restoring unit contents with a preserved timestamp
  can leave old settings loaded while systemd reports no reload needed. The
  handoff is therefore disabled pending a reliable loaded-state attestation.
  The file profile does not establish scheduler ownership or authorize handoff.
  Full [CI run 48014085696](https://github.com/mehrnet/t4panel/actions/runs/48014085696)
  passed for `3dd3807`; all six downloaded artifacts passed their checksums.
- [ ] Establish a coordinated, bot-safe attestation of the unit state actually
  loaded by systemd before enabling scheduler handoff. A host-wide reload can
  affect other units and must not be used on Pizza as a shortcut.
- [ ] Report bot-level PHP, webhook, scheduler, health and useful logs to the
  owner. Report unavailable or stale information honestly; do not expose
  systemd unit state as the product's bot health model. PHP and scheduler
  observations are bot-scoped and CI-verified; webhook health remains unknown
  until the shared runtime manager can report actual local Bot API ownership.
  The deployed workspace validates and bounds reports, and treats missing
  lifecycle data as unknown with controls disabled. A read-only observation of
  the installed test-bot agent found that it uses this older report format; no
  Telegram observation socket was present. A newer uninstalled agent binds
  reports to the requested bot. This is not a live health or delivery proof.
- [x] Add an opt-in, owner-scoped observation of a test bot's local webhook
  URL state and pending-update count without exposing its URL or token. Full
  [CI run 48004106927](https://github.com/mehrnet/t4panel/actions/runs/48004106927)
  passed for `4ad34c77f5f181e1d086d64656cdec0cb73bbcd8`, including synthetic
  local Bot API, bot and peer authorization, browser fallback, and Debian 12
  systemd socket and timeout checks. All six artifact checksums verified; the
  runtime archive SHA-256 is
  `49021de096e1edd8c2e792e1e512790c98d2654ab2c17539106e2aefa7bff84d`.
  A matching URL does not establish delivery or ownership. The observer is not
  installed on Pizza and the complete telemetry and runtime handoff remain open.
- [x] Capture bounded, bot-isolated persistent scheduler output and pin the
  scheduler independently from the agent's mutable `current` link. On the
  two-test-bot `pizza-next` zone, the `c9a71ca` runner is installed and both
  bots completed subsequent scheduled runs successfully. The exact running
  scheduler, hash-pin rejection, PHP output isolation and a surviving PHP child
  across supervisor failure and scheduler restart passed isolated
  [run 48999677803](https://github.com/mehrnet/t4panel/actions/runs/48999677803).
  The deployed workspace and `4347ba6` agent now support the field. Each
  test bot's runtime response matched its own log, denied its peer's session
  and reported a matching webhook on simultaneous reads. The exact-binary
  [rollback rehearsal](https://github.com/mehrnet/t4panel/actions/runs/49031874650)
  and [browser checks](https://github.com/mehrnet/t4panel/actions/runs/49000587444)
  passed. The one-off rollout record is under
  `/root/t4panel-artifacts/scheduler-output-c9-wBcokkAb`; it is not a general
  production installer or proof of customer migration readiness.
- [x] Measure 10, 25 and 50 one-second synthetic cron jobs with the exact
  scheduler binary observed running on `pizza-next`, in an isolated CI
  container limited to two vCPUs, 1 GiB RAM and no swap. In
  [run 48935799065](https://github.com/mehrnet/t4panel/actions/runs/48935799065),
  first-start to last-completion times were 4.96, 12.96 and 25.20 seconds;
  all jobs completed with at most four concurrent runs and no recorded
  capacity skips or coalescing. See [the fixture](docs/scheduler-capacity.md).
  This does not measure real PHP, FPM, Telegram or production-zone capacity.
- [x] Reduce short-job queue delay without permanently increasing polling for
  long jobs. Full [CI run 48935557523](https://github.com/mehrnet/t4panel/actions/runs/48935557523)
  passed for `824b603`; [the paired synthetic comparison](https://github.com/mehrnet/t4panel/actions/runs/48937829738)
  measured median 50-job completion of 25.53 versus 16.63 seconds, with
  similar container CPU and peak memory. Exact-binary upgrade and rollback
  rehearsals against the running scheduler and agent passed in
  [run 48937873610](https://github.com/mehrnet/t4panel/actions/runs/48937873610)
  and [run 48937876722](https://github.com/mehrnet/t4panel/actions/runs/48937876722),
  including surviving cron children. The candidate agent and scheduler are
  active on `pizza-next`; both test-bot workspaces and scoped authorization
  passed after the switch. The switch is not crash-journaled and this does not
  establish real workload capacity or customer migration readiness.
- [x] Measure the installed scheduler with real tenant PHP CLI jobs against
  private MariaDB databases. First-batch completion took 0.88, 2.95 and
  5.60 seconds for 10, 25 and 50 tenants. Every tenant committed matching
  subscription changes and receipts. See [measurements and scope](docs/scheduler-capacity.md#scheduled-php-and-mariadb).
- [ ] Load-test the shared services with representative tenant and cron counts
  on isolated infrastructure, and establish resource and latency thresholds.

**Exit gate:** a test bot starts, stops and drains without duplicate or lost
cron/webhook work, using its selected PHP version and one runtime owner.

Both test bots also completed a cold backup using the repaired public-route
helper under umask 0077. The public app pages returned HTTP 200 after each
resume and each database restored in isolation. See [the capture record](docs/test-bot-backups.md#resume-with-working-public-routes).

## 5. Telegram delivery and zone change

- [x] Add an isolated loopback-only local Bot API webhook connector with
  pending updates preserved by default and unknown mutation outcomes surfaced.
  Full CI run [46820547475](https://github.com/mehrnet/t4panel/actions/runs/46820547475)
  passed for `9e45e6d8f326520828aef87d89b461abd563ec2f`; all six downloaded
  artifacts passed checksum verification. The runtime-config archive SHA-256 is
  `259ec8e9b4261faf24ae08e7f96faec7ccc68571dcb50a3bd6eceb4939d5fff5`.
  It is not connected to lifecycle control or installed on Pizza.
- [x] Validate protected bot-scoped webhook configuration and observe whether
  the local webhook URL matches without exposing it or claiming ownership.
  Full CI run [46835892674](https://github.com/mehrnet/t4panel/actions/runs/46835892674)
  passed for `fc4a7372acf0f903d74c1984230ea90c50c82575`; all six downloaded
  artifacts passed checksum verification. The runtime-config archive SHA-256 is
  `ca8152f5e8485324098c11949df9933510a010dae423358231fd61cfe547f238`.
  This candidate remains isolated and is not connected to the owner API.
- [x] Add an isolated, journaled webhook transition candidate and exercise a
  lost response after a mutation over loopback without repeating the request.
  Full CI run [46864064859](https://github.com/mehrnet/t4panel/actions/runs/46864064859)
  passed for `fc2c87303583436864eb3bf5fcfb19107533a04e`; all six downloaded
  artifacts passed checksum verification. The runtime-config archive SHA-256 is
  `92ff2c9f1d6ea5120eed09e21ca171fee6e0d204f37d99c313bf920f53d9eda9`.
  This does not establish a safe live handoff or pending-update retention.
- [x] Rehearse a bot-scoped lifecycle/webhook coordinator with shared lifecycle
  and scheduler locks, pinned configuration, unresolved-transition fencing,
  and a loopback Bot API that drops a response after applying a mutation. Full
  CI run [46874101283](https://github.com/mehrnet/t4panel/actions/runs/46874101283)
  passed for `d8b373741c0b6e39ecda45757cc0c6ecd9afc582`; all six downloaded
  artifacts passed checksum verification. The runtime-config archive SHA-256 is
  `495671b1bb515abe896a9b556e2aabbbf381b6bed88a64757860a7644273a17f`.
  This coordinator remains disconnected from live controls.
- [x] Fence standalone lifecycle actions on an unresolved webhook journal and
  serialize lifecycle, scheduler and webhook coordination. Full CI run
  [46875550025](https://github.com/mehrnet/t4panel/actions/runs/46875550025)
  passed for `722a37fb132a006f114f74ca0ba6bdd69b4609db`; all six downloaded
  artifacts passed checksum verification. The runtime-config archive SHA-256 is
  `7a3bb8964518604916eb1059c1d408e2afb2a76b47f312a447ec45b24a320b3e`.
  The coordinator remains disconnected from live controls and does not prove
  retained-update delivery, cross-zone transfer or uncertain-operation recovery.
- [x] Check webhook state before changing lifecycle state, block scheduler
  enable during unresolved handoff, and keep execution fenced through webhook
  attachment. Full CI run [46887380656](https://github.com/mehrnet/t4panel/actions/runs/46887380656)
  passed for `a90a8c2b55db1f14a3a532423ad5fc9de7fd0cef`; all six downloaded
  artifacts passed checksum verification. The runtime-config archive SHA-256 is
  `37fe66854707c8ec64d8d908e5bb78804df4190f08de870e93b0d75a8869626f`.
  This candidate remains isolated and does not prove delivery retention.
- [ ] Preserve pending Telegram updates by default. Persist accepted updates
  before acknowledgement, deduplicate retries, and verify local Bot API
  ownership and restart/outage recovery.
  An uninstalled polling candidate persists each returned update before
  advancing its Bot API offset and treats a lost response as uncertain. An
  observed empty queue is only a point-in-time observation; it does not prove
  that later updates cannot arrive or that local Bot API ownership transferred.
  [Telegram's getUpdates contract](https://core.telegram.org/bots/api#getupdates)
  confirms updates only when a later offset is requested; the candidate uses
  bounded short polling solely for the offline handoff rehearsal.
  Full CI run [47061002135](https://github.com/mehrnet/t4panel/actions/runs/47061002135)
  passed for `ead9aad04455fa1c95761438baaee7e9fbd3d6c8`, including an abrupt
  process exit before offset confirmation and synthetic pending updates carried
  through the two-zone encrypted inbox rehearsal. All six artifacts passed
  checksum verification; its runtime archive SHA-256 is
  `5bfe2c6833505e2cc8b2019f666ecb487388738a816d8ab156a68d9711798c00`.
  This does not establish real Telegram ownership transfer.
  The local Bot API connector exposes `close` without an automatic retry;
  [Telegram's Bot API documentation](https://core.telegram.org/bots/api#close)
  specifies webhook removal first and a possible early 429 response. Durable
  closure journaling now distinguishes a definite bounded 429 from an unknown
  result; unknown closure is not retried automatically. Reconciliation, fencing
  all other local API callers and a real two-server ownership rehearsal remain
  open. The journaled candidate is not installed or active.
  Full CI run [47081931573](https://github.com/mehrnet/t4panel/actions/runs/47081931573)
  passed for `71d20fa11ef71d3a0bda4c1abd7f6011d6776014`; all six downloaded
  artifacts passed their SHA-256 checks. Its runtime archive SHA-256 is
  `906bf1f4fe2a69d7c8610be813ea6f85223fa8194167547979a0463202176c3d`.
  The tests use synthetic local API responses and do not establish real Telegram
  closure or ownership transfer.
  The [official local-server migration procedure](https://github.com/tdlib/telegram-bot-api#moving-a-bot-from-one-local-server-to-another)
  also requires moving the closed bot's working-directory subdirectory to the
  target. This is not included in the inbox snapshot, and must be designed and
  rehearsed without starting the bot on both local servers.
  An uninstalled offline capture candidate archives relative state paths with
  a token- and operation-bound authentication key, can send the archive over
  pinned mutual TLS, and stages restoration. A combined synthetic fixture
  stages both the inbox and Bot API state with the same operation ID. Its caller
  can require the matching closure journal before capture, but must still fence
  all other local API callers and prove immutable source state. The staged tree can be prepared
  for an explicit non-root service identity. Its synthetic snapshot, permission
  and mTLS fixtures passed in [CI run 47649641384](https://github.com/mehrnet/t4panel/actions/runs/47649641384).
  Real-version compatibility, all-caller fencing and live verification remain open.
  A newer uninstalled target installer authenticates and stages the archive,
  journals and publishes without overwriting an existing target, and keeps the
  candidate target lifecycle and inbox fences held. A non-authorizing inspector
  reports observed inode locations after interruption. The focused
  [CI run 47702655909](https://github.com/mehrnet/t4panel/actions/runs/47702655909)
  passed for `496e02c`, including synthetic closure, mutual TLS transfer,
  target fencing, conflicts, interruption and peer independence. The packaged
  artifact, genuine Telegram state, central ownership and reconciliation still
  require verification; the candidate does not authorize activation.
  An uninstalled legacy inbox importer can verify a protected, authenticated
  offline copy and atomically import its numeric pending updates as uncertain.
  Done-only IDs become unverified receipts and do not expire through normal
  cleanup. The candidate holds authenticated redelivery as an uncertain update
  for an explicit owner decision and rejects conflicting payloads.
  Focused [CI run 47704224299](https://github.com/mehrnet/t4panel/actions/runs/47704224299)
  passed for `ac83644`, including process exits before and after commit,
  target fencing, wrong-bot authentication, changed snapshots and peer
  independence. Source completeness, authenticated live capture, old-worker
  drain, unobserved receipt reconciliation and a safe ownership handoff remain open.
  The uninstalled Botsaz draft can copy numeric pending and done files while
  holding the selected transition fence; its receipt reports source completeness
  as false and execution drain as unknown. [Botsaz CI run 47708608241](https://github.com/mehrnet/botsaz-zone/actions/runs/47708608241)
  passed for `6cd6a9e`, including private output and a shared-key authenticated
  synthetic capture. Its digest is checked by the Python importer's contract
  fixture; that historical receipt format predates epoch binding. This does not verify local Bot API retries, distinguish key
  holders or exclude old/uncoordinated writers.
  The exact CI-built Botsaz capture was imported into a fenced t4panel target
  in [cross-runtime run 47709361950](https://github.com/mehrnet/botsaz-zone/actions/runs/47709361950),
  including wrong-key rejection, repeat import and peer isolation. The newer
  [full Botsaz run 47709361915](https://github.com/mehrnet/botsaz-zone/actions/runs/47709361915)
  passed for `914ca8e`; its downloaded archive SHA-256 is
  `553a08c630357daa60dbdb993340d464f23dfd386aef79b0f161137b29a514c6`.
  The candidate update-status view also lists unverified completion IDs and
  their exact count without exposing payloads. Authenticated redeliveries are
  quarantined for owner review. Focused [CI run 47708506537](https://github.com/mehrnet/t4panel/actions/runs/47708506537)
  passed for `1b961f7`.
  A read-only metadata check on 2026-12-06 found one legacy truncated-SHA256
  completion marker in test bot `8863203143`'s old inbox. A newer candidate
  preserves such opaque markers without inventing an update ID or treating
  them as verified completions. Focused [CI run 47711212299](https://github.com/mehrnet/t4panel/actions/runs/47711212299)
  passed for `3d6871d`.
  [Cross-runtime run 47711578980](https://github.com/mehrnet/botsaz-zone/actions/runs/47711578980)
  used the CI-built Botsaz candidate `d036570` with that t4panel revision and
  synthetic closed Telegram state, checking authenticated capture, both opaque
  marker formats, encrypted state transfer, fenced import and peer isolation.
  [Full Botsaz run 47711578969](https://github.com/mehrnet/botsaz-zone/actions/runs/47711578969)
  passed; its downloaded archive SHA-256 is
  `3e24521ed20e73629b26891740ddd3894e17d5f152be6ab00f0e5a3e7988db95`.
  None of these synthetic checks establishes live ownership or source drain.
  The latest receipt also binds the target ownership epoch. Full
  [t4panel CI run 47712159050](https://github.com/mehrnet/t4panel/actions/runs/47712159050)
  passed for `8c50e1f`; all six downloaded artifacts passed their SHA-256
  checks, including runtime archive
  `7ae9158b2eadc5b7cf7588745df6400486e0e697d40b2a47571f6a51f643c699`.
  Its static web artifact was deployed as Worker version
  `13ebf67d-aacb-4208-9a59-a4699934e25f`; the live index, all nine assets and
  the `8863203143` file-manager route matched the downloaded artifact. The
  prior Worker version was `d5971ded-d49f-4a08-9c4e-a3053f9d42d6`.
  [Botsaz CI run 47712301978](https://github.com/mehrnet/botsaz-zone/actions/runs/47712301978)
  and [cross-runtime run 47712302028](https://github.com/mehrnet/botsaz-zone/actions/runs/47712302028)
  passed for `27efb3e`, including stale-epoch rejection. The downloaded source
  archive SHA-256 is `4b09d6d58bf0ecb157378358aa9af3bfbdfeb139bf970e47982b8b47fd5358ea`.
- [x] Bind transferred legacy inbox and journal evidence to both zone names,
  the bot, operation, epoch, source generation and captured content. Focused
  [t4panel run 47883251032](https://github.com/mehrnet/t4panel/actions/runs/47883251032)
  passed for `16f6c56`, including wrong-zone, tampering, retry and interrupted
  transfer checks. [Botsaz cross-runtime run 47883503532](https://github.com/mehrnet/botsaz-zone/actions/runs/47883503532)
  and [two-zone run 47883503538](https://github.com/mehrnet/botsaz-zone/actions/runs/47883503538)
  passed for `bd36f4b`, with the exact t4panel candidate pinned. The full
  [Botsaz run 47883503549](https://github.com/mehrnet/botsaz-zone/actions/runs/47883503549)
  passed and its downloaded experimental archive checksum verified:
  `9adf09ade9c382fdeb8ecc5a92a47e311330c442e3a70e09fc78a49a6acf8d72`.
  The shared-key binding is not an independent zone signature, and neither
  source drain nor live ownership transfer has been established.
- [x] Rehearse a bot-scoped durable update inbox, authenticated loopback
  receiver, bounded supervisor and PHP-FPM dispatch on isolated infrastructure.
  The candidate retains completed IDs for a finite window, fences uncertain
  executions, coordinates with lifecycle drain, and has an offline authenticated
  snapshot, restore and local replay ledger. Full CI run
  [46981503582](https://github.com/mehrnet/t4panel/actions/runs/46981503582)
  passed for `19a416f60ee652571da558afdb8553826d306d9c`; all six downloaded
  artifacts passed checksum verification. The runtime-config archive SHA-256 is
  `035d2ee7adc95e7d1205e7f0ff95a621b86bcf8cea8e3a825050370c5913b0c0`.
  CI includes a real PHP-FPM early response and shutdown callback, a synthetic
  systemd process kill/restart, and snapshot restore failure tests. The
  candidate is not installed or connected to Telegram on a live zone.
- [x] Release the test-bot intake lock before sending a paused webhook or
  health response. The earlier main run 48036321357 found contention when the
  client resumed intake immediately after a response. Focused
  [CI run 48037466535](https://github.com/mehrnet/t4panel/actions/runs/48037466535)
  passed twenty repetitions on Python 3.11 and 3.14, including a direct
  lock-at-response assertion. This receiver remains uninstalled.
- [ ] Rehearse the exact newer runtime, control bridge and web artifacts on a
  disposable zone. Establish Telegram ownership and pending-update retention,
  owner-visible uncertain-outcome handling, process restart, power-loss and
  cross-zone recovery before activating the service for either test bot.
- [ ] Implement durable zone-change with target readiness, transfer lock,
  source write fencing, request and cron drain, initial copy, final sync and
  database verification before target activation.
  An uninstalled lifecycle candidate can persist a per-bot migration marker
  after stop and drain, preventing lifecycle restart and webhook reattachment.
  A matching offline source-runtime-stopped attestation signs the marker digest
  after checking state and drain. It cannot authorize the complete source-fence
  transition. It does not fence direct writers or provide an automated
  safe release, a trusted zone-key registry or proof that fencing remains in
  force across hosts.
  The candidate PHP bootstrap and cron lifecycle guard also treat a persistent
  migration intent or fence as stopped, even if the ordinary state file is
  missing. Full CI run [47064870622](https://github.com/mehrnet/t4panel/actions/runs/47064870622)
  passed for `3a3e093deb67c93fc96fb2d8f7ee2ad4cbff9a2f`, including PHP CLI,
  real disposable PHP-FPM, cron guard, missing-state and peer-isolation checks.
  All six downloaded artifacts passed checksum verification; its runtime
  archive SHA-256 is
  `44f32ecfc831fa15564a40aadd52c4732b81dec1b222b01f6c1f13f1f226f817`.
  This candidate is not installed live.
  An offline coordinator candidate stages owner access denial, agent-write
  drain, an operation-bound intent and session epoch change, inbox pause and
  the restart fence, retaining any applied fences on failure. It assumes the
  agent uses those configured roots and does not drain
  Telegram's own queue or fence external database/filesystem writers.
  Full CI run [47057554867](https://github.com/mehrnet/t4panel/actions/runs/47057554867)
  passed for `a0ed633d25d9fe5de3795d002f4e3f083bb2e9e4`, including staged
  source fencing and the systemd router rehearsal. All six artifacts passed
  checksum verification; its runtime archive SHA-256 is
  `06b77374d0338ff6a8ffae70c0952b7999ddab0f6c939ae00ede1d9cdc9d5e18`.
  This run predates operation-bound source intents and encrypted transport.
  Full CI run [47058813899](https://github.com/mehrnet/t4panel/actions/runs/47058813899)
  passed for `90a4f0252fa78ef425a66a3a7f20a9a9aeb65f45`, including denial of
  a fenced start through the lifecycle systemd socket and a fenced router-policy
  write through the packaged agent. All six artifacts passed checksum checks;
  the agent archive SHA-256 is
  `e68bdd49c2c3d026f1fc75130cc2c60d3d4f90b27504759af68f35d407acd615`.
  The candidate has not been installed on a live zone.
  Full CI run [47059330113](https://github.com/mehrnet/t4panel/actions/runs/47059330113)
  passed for `ffe5ec9bfaaed3503d31233cdddb6710b581c8a2`, including an
  operation-bound source fence and stale-session denial through the packaged
  agent after reopening its test access gate. All six artifact checksums passed;
  its agent archive SHA-256 is
  `9cb289b377ed71ed908d317b649de7c8fdc521f088aa5180621060c10019f056`.
  An unconnected D1 ownership candidate provides epoch-checked transitions and
  records the last completed operation for response-loss inspection. Its
  fence confirmation is a caller assertion, not proof that a zone is fenced;
  it does not change placement, issue grants or communicate with agents.
  A separate HMAC proof primitive binds both zones, bot, epoch, operation,
  evidence digest and proof type, with a proof-bound compare-and-swap helper.
  It is not integrated with an agent; a caller must supply a trusted zone-key
  lookup and an independent evidence verifier, which are not yet implemented.
  An unconnected D1 batch candidate atomically updates the ownership record and
  bot placement after a signed target-ready claim; a failed guard rolls both
  back. The isolated Workers/D1 job in CI run
  [47084091102](https://github.com/mehrnet/t4panel/actions/runs/47084091102)
  passed stale-placement, forced-rollback, concurrent-activation, replay and
  peer-isolation checks. This uses Wrangler's local D1 runtime; it is not a
  deployed Cloudflare database or zone rehearsal. The old ownership-only
  target activation path is removed. Trusted evidence and agent enforcement
  are still required before this can control a live handoff.
  Full CI run [47086237804](https://github.com/mehrnet/t4panel/actions/runs/47086237804)
  passed for `4a273bdf22db686a24d2d5899d7ff052d920fd4e`, including the full
  placement schema and evidence rejection. All six downloaded artifacts passed
  checksum verification; its runtime archive SHA-256 is
  `6f4244544a50b8201f22a5da62974264363bb79e3d18fdaca075fdb1d9054408`.
  This does not install the candidate or verify real zone ownership.
  An uninstalled optional agent epoch fence can reject legacy and stale owner
  sessions per bot. It does not fence PHP, cron, direct writers or in-flight
  requests, and reverting its configuration can re-enable old tokens. A local
  epoch compare-and-swap helper and an opt-in central epoch exchange exist in
  source, but are not wired into the migration coordinator or durable agent
  configuration. Both sides must be provisioned together before enabling them.
  Full CI run [47054585563](https://github.com/mehrnet/t4panel/actions/runs/47054585563)
  passed for `24791b1ec5efd3570a06601f235fc7500467e5ce`, including epoch
  contention, interrupted sync and a disposable agent revocation check. All
  six artifacts passed checksum verification; its agent archive SHA-256 is
  `df6de3c0ab861481de655498633219e45d29bd2e5a2943d84a92c99600d8ec90`.
  This run predates the opt-in central exchange and has not been deployed.
  Owner file and database writes revalidate the session after taking their
  mutation lock; direct writers and processes outside the agent are not covered.
  Agent-enforced ownership, source fencing, authenticated acknowledgments,
  trusted primary reads and end-to-end migration are still required.
- [ ] Provide a rollback path at every handoff. Once the target accepts writes,
  sync them back before returning to the source. Keep a verified recovery copy
  until cutover is confirmed.
  An uninstalled, same-host inbox-only rollback candidate compares authenticated
  source and target snapshots, fences both runtimes and keeps the previous inbox.
  It does not roll back bot files or databases, and its local ledger is not a
  distributed ownership fence. An offline reconciliation candidate records an
  aborted or completed interruption only when both inboxes prove the outcome;
  neither zone is automatically activated. Full CI run
  [47051633275](https://github.com/mehrnet/t4panel/actions/runs/47051633275)
  passed for `421c415d38426f96af674877d6fb5cb88c353eda`, including interrupted
  copies, failed recovery-copy sync, a lost completion record, unauthorized
  reconciliation, and missing backup rejection. All six downloaded artifacts
  passed checksum verification; the runtime archive SHA-256 is
  `652a9b89687d7b20b39a8c1fe5bbeccf9ea5146c1f280e8c7bf942a93358d3ed`.
  No live handoff or complete bot rollback is established by this rehearsal.
- [x] Rehearse a cold return after the target has accepted writes. Two isolated
  zones ran PHP-FPM, the shared cron runner and MariaDB. The dispatcher died
  after PHP committed update 11. Dispatch stayed blocked until the fixture
  checked the effect and acknowledged the update. A fresh reverse capture
  restored the target's database, private tree and inbox receipts. The
  returning zone handled new work while the former owner rejected webhook and
  cron execution. Telegram state and routing were synthetic in this rehearsal.
  [GitHub Actions run 49074720301](https://github.com/mehrnet/t4panel/actions/runs/49074720301)
  The rehearsal also passed using the extracted runtime package and packaged fixture dependencies
  in the `closed-recovery-two-zones-packaged` job of
  [full CI run 49077733376](https://github.com/mehrnet/t4panel/actions/runs/49077733376).
- [ ] Test interruptions and loss of connectivity at each transfer step using
  two disposable zones; verify one active writer, retained updates and matching
  data before attempting either live test bot.
  An uninstalled mTLS snapshot transport candidate authenticates pinned peer
  certificates and HMAC-protected inbox snapshots; it stores a snapshot without
  activating it. It is not a network service, does not transfer complete bot
  data, and requires real-zone verification and certificate provisioning. A combined
  two-zone fixture exercises that transport with source fencing and target
  inbox restore, including synthetic local Bot API polling; it does not contact
  Telegram or move live bot data. A newer combined fixture journals a synthetic
  local API closure before capturing state; real local API caller fencing and
  Bot API ownership verification remain open.
  Full CI run [47058278153](https://github.com/mehrnet/t4panel/actions/runs/47058278153)
  passed for `f660c4a8a010d2feda488730d6cfc5a42e41e694`, including mutual TLS,
  wrong peer and key rejection, interrupted transfers, conflicting replay and
  a lost receipt. All six artifacts passed checksum verification; its runtime
  archive SHA-256 is `79628ede483a00b0186cf03e11c0e49fdf1d4fcc72bc57c997f1028c6fbd5ecf`.
  This run predates the combined handoff and polling-drain fixtures.
  Full CI run [47059607974](https://github.com/mehrnet/t4panel/actions/runs/47059607974)
  passed for `6c0c1a5d87afad5d595e61586dda9170098f029d`, including the combined
  fenced source, pinned TLS transfer, target restore and single synthetic
  execution. All six artifacts passed checksum verification; its runtime archive
  SHA-256 is `d832260a2cb704e56905902224c1616686dbc7494072f3ecc95ec00df424d789`.
  This run predates the local Bot API polling-drain addition and is not a live
  migration or evidence of complete bot-data transfer.
  Full CI run [47062248170](https://github.com/mehrnet/t4panel/actions/runs/47062248170)
  passed for `28cea91093e71c3d0a35d2b6c819d71195271290`, including source
  fencing, polling crash recovery and the combined handoff rerun using the
  extracted runtime archive. All six artifacts passed checksum verification;
  its runtime archive SHA-256 is
  `ab3dd0bd452e3beb92c13d87336283c5c6f35aae31e73f3c86625f7064542195`.
  The transport fixture in this run used a local socket pair, not public ingress.
  Full CI run [47063667347](https://github.com/mehrnet/t4panel/actions/runs/47063667347)
  passed for `2fb916fd16a101dbf8c34f84f09482c1ebb9b9bb`, repeating the
  encrypted handoff over loopback TCP from the extracted runtime package. All
  six artifact checksums passed; its runtime archive SHA-256 is
  `24c9010393502692473a421f1c0d6ed1f6a5813f99649b1c78fcb0f1a9c8ab39`.
  Neither run verifies the public network or transfers real Bot API state.

**Exit gate:** two-zone create, transfer, failure recovery and rollback work
end to end without concurrent writers or lost accepted updates.

## 6. Deployment and migration off Botsaz

- [x] Rehearse agent upgrade and rollback with the actual CI candidate,
  dedicated identity, configuration and health checks on isolated
  infrastructure. The agent now persists route policies under its systemd
  state directory; preserve those files and the root-owned router
  applied-state document during updates. See the [latest rehearsal](docs/agent-upgrade.md#exact-latest-ci-candidate-rehearsal).
- [ ] Inventory current owner, operator and consumer workflows, command logs,
  package catalog, scheduled backup and installation gaps. Define the client
  migration and compatibility plan.
  The local source comparison is recorded in
  [Botsaz replacement inventory](docs/botsaz-replacement-inventory.md). It
  identifies operator and zone workflows as well as candidate t4panel gaps;
  actual deployed consumers, credentials, schedules and records remain to be
  verified before a compatibility or retirement decision.
- [ ] Record each bot's placement, working tree, backup recovery point,
  webhook and scheduler owner; reject stale controller reports.
- [ ] Cut over only authorized test bots first. Verify the backup and handoff,
  observe health and logs, and keep recovery available. Do not move customer
  bots without a separately authorized production rollout.
  On 2026-12-10, `8863203143` was cold-migrated to the new `pizza-next`
  zone with a fresh fenced snapshot and closed local Telegram state. The new
  webhook, shared scheduler, existing-session relay, owner workspace and
  scoped file operations were verified. Eleven incoming updates received
  completion receipts. A write-aware reverse migration still needs a rehearsal. See
  [new Pizza staging](docs/new-pizza-staging.md#test-bot-cutover).
  The second test bot was subsequently cold-migrated with its fresh database,
  files, closed Telegram state and historical inbox markers. Both schedulers
  have run on the new zone. The user confirmed both replied to `/start`.
  Write-aware recovery remains unverified.
- [ ] Migrate consumer clients and retire legacy credentials and services only
  after the appropriate observation window and a successful recovery exercise.

**Exit gate:** all authorized migrated bots and clients are served by t4panel,
with tested operational, backup, restore, and rollback procedures.
