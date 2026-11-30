# Router rules and version control

The zone agent offers an authenticated `POST /v1/router/{bot}/preview` endpoint
for bots authorized by a zone-scoped session. It validates literal, absolute
blocked paths and returns Caddy matchers. It never persists or applies rules.
CI run [46331049194](https://github.com/mehrnet/t4panel/actions/runs/46331049194)
exercises it across static and dynamically discovered fixture bots, including
cross-bot denial. Public routing still uses the operator-owned Caddy
configuration. Before allowing application, normalize
request paths consistently with Caddy, retain mandatory secret and Git denials,
serialize concurrent updates, validate the complete candidate configuration,
and atomically reload with rollback. The helper must only control one bot and
must not execute user-provided Caddy configuration. The rule preview is not an
access-control enforcement mechanism.

The current `file_server` approach also needs a symlink boundary: Caddy's
documented site root does not sandbox symlink targets, so a link under one bot
can reach files outside that root if the Caddy identity can read them. A
blocked-path list alone cannot prevent this. See the [Caddy file server
documentation](https://caddyserver.com/docs/caddyfile/directives/file_server).
Public PHP and static serving remain gated on a design and test that prevents
both tenant-created links and links introduced by package imports.

The pilot bot's Git repository has the upstream Mirzabot 0.9 commit
`6c0944b2cad444bc7c83e7882c012cc7ef75a070` at
`refs/t4panel/upstream/mirzabot-0.9`. The live working tree is untracked and
has no HEAD commit. Do not run `git reset --hard` or `git pull` there: either
can overwrite the tenant's configuration, runtime files or working queue.
A usable update flow needs an initial baseline, a separate record of local
changes, a backup, and an explicit three-way merge preview. Handle Git hooks,
filters, credentials and untrusted repository configuration before exposing
Git operations through the agent. Tests should cover conflicts, interrupted
updates and concurrent file edits. This documentation does not claim a Git
management API or UI is implemented.
