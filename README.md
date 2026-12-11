# t4panel — Telegram Bot Panel

t4panel is an owner workspace for PHP Telegram bots. Each bot ID and password opens one workspace for that bot’s files and MariaDB database.

## Components

| Path | Component | Responsibility |
| --- | --- | --- |
| `web/` | SolidJS and TypeScript | Owner workspace for `t4panel.mehrnet.com` |
| `api/` | TypeScript | Owner authentication, bot placement and grants for direct zone access |
| `crates/t4panel-agent/` | Rust | Zone-local access to bot files and MariaDB using bot-scoped permissions |
| `contracts/` | TypeScript | Shared workspace routes and view identifiers |

The browser signs in at `t4panel-api.mehrnet.com`. The API verifies the
bot credentials and exchanges a short-lived grant with the assigned zone.
The browser reads files and database pages directly from that zone using
the returned 60-minute access token.

| Workspace route | View |
| --- | --- |
| `/<botId>` | Bot overview |
| `/<botId>/filemanager` | File manager |
| `/<botId>/database` | Database viewer |

## Test zone

The two authorized test bots, `8863203143` (@aex_test_2_bot) and `8973044179`
(@aex_test_1_bot), were cold-migrated from the original Botsaz zone to the
separate `pizza-next` t4panel zone. Their worktrees, databases, local Telegram
state, routes and shared scheduler now run there. Runtime ownership and
installed versions can change; verify them before operating on either bot.
File and database write access is bot-scoped and depends on the installed
agent's configuration.

Live development and testing are limited to these two bots. Shared-service
changes and disruptive tests run on isolated infrastructure. The target shared
router, FPM and scheduler support the test zone, not a completed production rollout.
See [TODO.md](TODO.md) for verified features, open gaps and rollout evidence.
The [new Pizza staging record](docs/new-pizza-staging.md) describes the two
test-bot migrations. Customer Botsaz placements and the original Pizza domains
remain unchanged; the new zone is not yet a Botsaz replacement.

## Target runtime

Each bot has one non-bare Git working tree at `/t4panel/<botId>/`,
one MariaDB database with bot-scoped credentials, and one zone-assigned
subdomain. The working tree is the document root and the execution
directory for PHP-FPM and cron. Package files can use their existing
layout. The public router keeps its blocked-path policy outside that tree and
denies reserved paths such as `.git/` and credential files. The authenticated
File Manager browses the working tree independently of this policy. PHP can
include private files subject to
the bot's filesystem permissions. Keep secrets out of Git history and
store operator-managed credentials outside the document root.

A successful file-manager save replaces the file atomically and takes
effect in the live tree immediately. The target Git workflow will provide
history and recovery, and package updates will preview a three-way merge
against the previous upstream commit before applying approved changes while
the bot is paused. Read-only Git history is available for the test bots, and
operator-only snapshots were restored in isolated rehearsals. Owner-facing
full backup, restore and package updates remain open.

The zone runs shared routing and scheduling services with dedicated
bot worker identities. The current shared scheduler runs a configured PHP CLI
entrypoint using the bot's selected PHP version, as do webhook and web
execution. General per-job scheduling and FastCGI jobs remain open. Profiled
workers begin with OPcache disabled. A cache-enabled configuration must
verify live-file revalidation before use.

The target runtime describes the intended design. Package updates, full backup
and recovery, webhook handoff and a production shared-runtime rollout remain
open; the pilot does not establish that these are ready for customer migration.
See [migration safety candidates](docs/migration-safety-candidate.md) for the
isolated ownership, inbox transfer and recovery work and its current limits.

## Static website

`t4panel.mehrnet.com` serves the SolidJS build from Cloudflare Workers
Static Assets. Build and verify the web artifact in GitHub Actions, download
the successful commit's `t4panel-web-<commit>` artifact, and verify its
SHA-256 manifest. Extract it into an isolated directory and deploy it using a
copy of `web/wrangler.jsonc` whose assets directory points to that extraction:

```sh
sha256sum --check t4panel-web.tar.gz.sha256
mkdir -p dist
tar -xzf t4panel-web.tar.gz -C dist
wrangler deploy --no-bundle --config wrangler.json
```

The web Worker serves static assets. The central login Worker and zone
agent endpoints have separate hostnames. See the
[direct browser access runbook](docs/browser-access.md) for zone
registration, credential preservation, and refresh behavior.

## Development and CI

Use Node.js 22.16 or later, npm, and Rust 1.85 or later with rustfmt and Clippy
on the build host. For this workspace, builds and tests run in GitHub Actions;
do not build the project on the development machine.

```sh
npm ci
npm run dev
npm run check
```

On an authorized build host, `npm run build` compiles the TypeScript workspaces
and web app into `web/dist/`; `cargo build --workspace --locked` builds the agent.

`npm run check` runs API tests, builds the shared contract, checks and builds the web app, verifies source line budgets, and runs Rust formatting, Clippy, and Cargo tests. TypeScript and TSX source files have a 250-line file limit and a 50-line function limit. Rust source files have a 250-line file limit. Clippy enforces a 50-line function threshold and a cognitive complexity threshold of 15.

The repository includes owner access, bot-scoped file and database operations,
and isolated runtime and recovery fixtures. See [workspace operations](docs/workspace-operations.md)
for operation limits and the recorded pilot status.

## CI and agent artifacts

The [CI workflow](.github/workflows/ci.yml) runs repository checks on pushes
and pull requests. It uploads source, executable, runtime, router, offline
backup and web bundles with SHA-256 checksums under artifacts named for the
source commit. CI tests the extracted agent and its contracts. Service
installation and rollback testing are tracked in [TODO.md](TODO.md).
