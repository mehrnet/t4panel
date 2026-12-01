# t4panel — Telegram Bot Panel

t4panel is an owner workspace for PHP Telegram bots. Each bot ID and password opens one workspace for that bot’s files and MariaDB database.

## Components

| Path | Component | Responsibility |
| --- | --- | --- |
| `web/` | SolidJS and TypeScript | Owner workspace for `t4panel.mehrnet.com` |
| `api/` | TypeScript | Owner sessions, bot ownership, zone assignment, and routing requests to the assigned agent |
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

## First Botsaz integration

Start by giving `8863203143` (@aex_test_2_bot) a read-only workspace. Verify isolation against `8973044179` (@aex_test_1_bot) before enabling access for both. Botsaz will continue to run PHP, MariaDB, Telegram webhooks, and cron during the pilot. The agent will use existing deployment metadata to resolve file paths and a bot-scoped, read-only MariaDB account to list tables.

Live development and testing are limited to these two bots. Shared-service changes and disruptive tests run on isolated infrastructure.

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
effect in the live tree immediately. Git commits are available for
history and recovery. Package updates preview a three-way merge against
the previous upstream commit, then apply the approved changes in place
while the bot is paused. A multi-file operation has a recovery snapshot,
and database changes have a separate recovery plan.

The zone runs shared routing and scheduling services with dedicated
bot worker identities. Cron supports PHP CLI and FastCGI. Both use the
bot's selected PHP version, as does webhook and web execution. Profiled
workers begin with OPcache disabled. A cache-enabled configuration must
verify live-file revalidation before use.

The live-write path is planned. The read-only pilot and earlier
deployment experiments provide the integration and isolation groundwork.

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
wrangler deploy --config wrangler.json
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

Open the URL printed by Vite to see the web scaffold. Run `npm run build` to compile the TypeScript workspaces and build the web app into `web/dist/`. Run `cargo build --workspace --locked` to build the agent crate.

`npm run check` runs API tests, builds the shared contract, checks and builds the web app, verifies source line budgets, and runs Rust formatting, Clippy, and Cargo tests. TypeScript and TSX source files have a 250-line file limit and a 50-line function limit. Rust source files have a 250-line file limit. Clippy enforces a 50-line function threshold and a cognitive complexity threshold of 15.

The repository includes owner access, HTTP forwarding, read-only file and database access, and offline fixtures. Live pilot enrollment and live working tree management are pending.

## CI and agent artifacts

The [CI workflow](.github/workflows/ci.yml) runs the repository checks on pushes and pull requests. It uploads a versioned agent source bundle and SHA-256 checksum under an artifact named for the source commit. CI verifies both the source and platform-specific executable bundles, runs the Rust tests from the extracted source, and smoke-tests the extracted executable. Run `cargo run --locked -p t4panel-agent -- capabilities` locally to inspect the agent contract response. Service installation and rollback testing are tracked in [TODO.md](TODO.md).
