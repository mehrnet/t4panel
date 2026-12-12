# Botsaz replacement: source inventory and migration gaps

This inventory compares the local Botsaz web, API and zone source with the
t4panel repository on 2026-12-07. It is not an inventory of live customer bots,
registered clients, actual backups or current zone health. Source candidates
are not necessarily installed. Only the two designated test bots may be used
for live development or migration; customer cutovers require separate scope.

## Consumers and interfaces

| Consumer | Botsaz source evidence | t4panel status and remaining work |
| --- | --- | --- |
| Bot owner | The Botsaz operator UI creates and operates bots, but is not evidence that every owner uses that UI. Bot software can have its own Telegram admin flows. | The t4panel workspace signs in by bot ID and password, receives a bot-scoped zone session and offers overview, files and database pages. Confirm credential enrollment, rotation, recovery and existing owner workflows before changing access. |
| Operator | `botsaz/src/pages/BotsPage.jsx`, `PackagesPage.jsx`, `ZonesPage.jsx` and `src/state/app.jsx` call the central API for bots, packages, zones, operations and command results. The bot detail page also reads zone upload and cron status. | The tenant workspace is not an operator console. Provisioning, catalog and version management, zone administration, command inspection, retries and audit visibility need operational replacements or an explicitly maintained transition interface. |
| Automated API consumer | `botsaz-api/src/app.ts` exposes root/zone APIs and legacy action aliases. A search of the local `dar-api`, `control-api` and `miyan-api` sources found no direct `botsaz` references; this does not establish that other clients or deployed configurations do not use them. | The central browser Worker provides bot session issuance; the agent exposes separate bot-scoped workspace and runtime endpoints. These contracts are not wire-compatible with Botsaz's operator API. Inventory deployed callers and migrate or deliberately bridge them before retiring the legacy API. Do not copy root credentials into browser clients. |
| Zone | Botsaz accepts central commands, sends heartbeats and reports command results. Package catalogs, PHP execution, cron, uploads, webhooks and local Bot API state are zone concerns. | t4panel has isolated agent, router, PHP, scheduler and handoff candidates. Their presence in source or CI does not establish that they are installed together, that a live zone is managed by them, or that operations have completed. |

The operator API includes `/v1/bots`, bot lifecycle, cron, backup, version and
zone-change actions, `/v1/packages` and package-version actions, `/v1/zones`,
`/v1/zone-commands`, audit and operational summaries. `botsaz-api/src/app.ts`
also routes aliases such as `/v1/create` and `/v1/backup`. The web UI additionally
uses zone upload-session and cron-status endpoints. Migration must account for
request and response semantics, authorization, idempotency, async status,
retries and historical command records, not just endpoint names.

For the test-zone cutover, the operator identified the Botsaz runtime services
as the required consumers. Acceptance covers local Telegram webhook delivery,
the tenant PHP handler and outgoing reply, scheduled PHP jobs, and the public
web path. No external API client was identified. On 2026-12-12 a search of
application source under the local `mehrnet` and `aedark` checkouts found the
literal central API hostname only in the Botsaz UI and API repositories.
The test-zone operator can evaluate these four paths directly without
implementing legacy API aliases as a prerequisite.

## Capability comparison

| Workflow | Source evidence and replacement gap |
| --- | --- |
| Create bot and restore SQL | Botsaz's create dialog chooses a zone, package, version and package-specific fields; it can defer the webhook while a raw SQL upload is restored and defaults to preserving pending Telegram updates. t4panel has individual worktree, database, router and runtime candidates, but no complete durable provisioning and restore workflow. Preserve token secrecy and the existing Telegram identity. |
| Start, stop and run cron | Botsaz offers lifecycle controls and manual cron execution. t4panel has bot-scoped lifecycle and scheduler control candidates; full webhook, PHP and cron drain, per-job configuration, manual runs and recovery remain open. A reported stopped or idle state must be supported by observations of the relevant writer and descendants. |
| Files and Git | The target is a single live bot-owned working tree used by PHP, cron and the file manager. t4panel has scoped file operations and read-only Git history on the two-bot `pizza-next` zone. Reviewed upstream imports, snapshots, conflict handling and Git HTTPS access remain to be implemented. Verify the actual runtime tree and access boundaries before relying on edits. |
| Database | t4panel has browsing, query and selected editing operations plus per-table import/export candidates. These are not a complete bot backup or unrestricted SQL restore. Complete schema support and durable results for writes whose response was lost. |
| Package and version | Botsaz's operator can manage package/version manifests, prewarm and test them, inspect migration plans and request upgrades or rollbacks. t4panel must pin upstream commits, review local changes, define package setup and schema compatibility, and provide recovery on failure; replacing the shared package runtime does not remove these customer-facing needs. |
| Backup and recovery | Botsaz exposes bot backup and SQL restore operations; actual scheduled-backup policies and destinations must be inventoried separately. t4panel's offline archive/dump/restore candidates require an already fenced snapshot. A consistent live backup, authenticated delivery, retention, scheduled backups, fresh-zone recovery and write-aware rollback are not complete. |
| Zone change | Botsaz exposes zone-change and command history. t4panel has uninstalled handoff candidates, but must establish a single runtime owner, preserve pending and uncertain Telegram updates and local Bot API state, transfer files/database/jobs, and verify recovery on two isolated zones. |
| Telemetry and operator recovery | Botsaz provides zone/service summaries, cron reports and command actions. t4panel can report some bot-scoped PHP and scheduler observations in the candidate; verified webhook ownership, useful logs, durable operation outcomes, zone capacity and an operator view are still needed. Unknown and stale observations must remain explicitly unknown. |
| Installation and upgrades | Botsaz's zone UI provides installer and upgrade actions. t4panel has versioned CI artifacts and isolated upgrade/rollback rehearsals, but still needs a repeatable fresh-zone installer, enrollment, per-bot provisioning, monitoring and verified upgrades for the exact deployed configuration. |

## Transition order

1. Identify real consumers and the operations, credentials, command history,
   package manifests, scheduled backup policies and URLs each relies on. Record
   only necessary metadata; keep credentials and customer data out of this repo.
   Define an explicit compatibility period for each consumer.
2. On separate infrastructure, install and roll back the exact candidate;
   rehearse complete backups and fresh restores, package upgrades, runtime
   supervision, bot-scoped scheduler fencing and Telegram/local API handoff.
   Test interruption and recovery without another live writer.
3. Before each authorized test-bot cutover, freshly verify placement, owner,
   worktree and database identity, scheduler and webhook ownership, pending
   updates and a usable recovery point. Fence and drain the old writers before
   capture. Do not infer completion from an accepted command or stale report.
4. Transfer and verify the full bot, including Git history, private files,
   database, scheduler settings, pending updates and local API state. Bring up
   one new owner, observe behavior, and retain a tested recovery path. Once the
   target has accepted writes, rollback must preserve or reconcile those writes.
5. Migrate each actual client with verified permissions and operation outcomes.
   Retire old credentials, commands and services only after their consumers and
   rollback obligations are accounted for. A test-bot rehearsal does not
   authorize migration or disruption of production bots.
