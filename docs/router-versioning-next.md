# Router rules and version control

The current `pizza-next` test zone has the generated Nginx router, Caddy
ingress, policy reconciler and lifecycle readiness bridge installed for the
two authorized test bots. Public-file and symlink-denial checks were run for
both routes; see [the staging record](new-pizza-staging.md). The original
Pizza customer deployment was not moved. The sections below retain historical
candidate and rehearsal details; check the installed version before acting.

The zone agent offers an authenticated `POST /v1/router/{bot}/preview` endpoint
for bots authorized by a zone-scoped session. It validates literal, absolute
blocked paths and returns Caddy matchers. It never persists or applies rules.
CI run [46331049194](https://github.com/mehrnet/t4panel/actions/runs/46331049194)
exercises it across static and dynamically discovered fixture bots, including
cross-bot denial. Public ingress uses operator-owned Caddy configuration and
the generated Nginx router. Applied rules must normalize request paths
consistently across both layers, retain mandatory secret and Git denials,
serialize concurrent updates, validate the complete candidate configuration,
and atomically reload with rollback. The helper must only control one bot and
must not execute user-provided Caddy configuration. The rule preview is not an
access-control enforcement mechanism.

The agent now stores per-bot blocked-path policies through authenticated
`GET`/`PUT /v1/router/{bot}/policy` endpoints. `GET` returns a strong ETag;
`PUT` requires that value in `If-Match` and returns HTTP 409 for stale edits.
The data is normalized, atomically written beneath the configured agent state
directory, and remains separate per bot. A root-owned path-triggered apply
service now reads only root-owned public-ready markers and validated bot policy
files, renders the existing constrained multi-bot Nginx config, runs
`nginx -t`, atomically replaces the config, reloads and health-checks the
router, and restores the previous config if verification fails. A transaction
journal lets the next apply recover an interrupted switch. The agent compares
the policy revision with the root-written applied-state file so the UI can
distinguish saved from active rules. See the [router apply runbook](public-router-apply.md).

These services are installed on `pizza-next` for the two test bots. Their
earlier isolated rehearsal did not itself change original Pizza routing.

The historical Pizza pilot candidate configures Caddy to terminate TLS and
forward to its loopback Nginx router. Nginx applies `disable_symlinks on`
before static or PHP path resolution. The CI workflow exercises the pilot
Nginx configuration against ordinary files and symlinks to a host-readable
file, `/etc/passwd`, and a sibling bot fixture. The pilot Caddyfile is checked
to ensure it does not serve tenant files directly. That fixed pilot candidate
was not deployed to original Pizza. This closes the symlink path for that fixed pilot
configuration when deployed; it does not implement generated multi-bot
routing or prove that future router renderers retain the restriction.

The repository now includes a constrained renderer for bot-specific Nginx
virtual hosts. It derives each hostname, worktree and FPM socket from a
validated numeric bot ID, accepts only literal blocked paths, keeps mandatory
private-path denials, rejects dangerous encoded path separators, and emits a
default 421 host. Its socket convention is `/run/t4panel-<botId>/web.sock`.
The renderer writes only to standard output; it does not overwrite the active
router configuration or reload Nginx. Disposable Nginx integration tests for
two bot hosts, readiness gating, custom blocks, symlinks and malformed
inventories passed [CI run 46337239236](https://github.com/mehrnet/t4panel/actions/runs/46337239236)
and [CI run 46337456961](https://github.com/mehrnet/t4panel/actions/runs/46337456961).
The generated router was subsequently rehearsed and deployed for the two
`pizza-next` test bots. A customer rollout remains outstanding.

Caddy's documented `file_server` site root does not sandbox symlink targets,
so do not restore direct Caddy file serving for tenant trees. A blocked-path
list alone cannot prevent this. See the [Caddy file server
documentation](https://caddyserver.com/docs/caddyfile/directives/file_server).
General customer provisioning remains gated on preserving this boundary for
tenant-created links and links introduced by package imports.

The historical original-Pizza pilot Git repository had the upstream Mirzabot 0.9 commit
`6c0944b2cad444bc7c83e7882c012cc7ef75a070` at
`refs/t4panel/upstream/mirzabot-0.9`. The live working tree is untracked and
had no HEAD commit at that observation. Do not run `git reset --hard` or `git pull` there: either
can overwrite the tenant's configuration, runtime files or working queue.
A usable update flow needs an initial baseline, a separate record of local
changes, a backup, and an explicit three-way merge preview. Handle Git hooks,
filters, credentials and untrusted repository configuration before exposing
write operations through the agent. Tests should cover conflicts, interrupted
updates and concurrent file edits. [Read-only history](git-history.md) was
subsequently installed and checked for the test bots on `pizza-next`; it does
not implement updates.
