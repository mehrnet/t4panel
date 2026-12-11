# Test-bot lifecycle control

The lifecycle manager supports only `8863203143` and `8973044179`. It is
installed for those test bots on `pizza-next`, not on the original Pizza
customer deployment. [The staging record](new-pizza-staging.md) describes the
installed versions and test results. The historical candidate descriptions
below should not be read as a current inventory of the test zone.
`PUT /v1/php/{bot}/lifecycle` accepts
`{"action":"stop"}` or `{"action":"start"}` from that bot's owner session.
The agent forwards the request over a root-owned, socket-activated Unix bridge;
the bridge verifies the peer UID and repeats the bot allowlist check.

Stop writes the durable `stopping` state before creating the runtime drain
marker. It withdraws the bot's public route, then waits for the scheduler lock
and PHP execution lock in that order. On success it records `stopped`. If work
does not drain before the timeout, it leaves the route withdrawn and the bot
fenced as `stopping`; retry `stop` to finish the drain. A route-apply failure
restores the previous running state when it is safe to do so.

Start keeps PHP and cron fenced while it obtains both exclusive locks, so a
retry cannot overlap work left by a timed-out stop. It records `starting`,
verifies the PHP-FPM socket and enables the route, records `running`, and only
then removes the runtime marker. If any step fails, it restores the marker and
attempts to withdraw the route. If the route is already enabled and no
lifecycle state exists, it verifies readiness and adopts the running state
without interrupting existing work.
The persistent state at `/var/lib/t4panel-lifecycle/{botId}.json` complements
the `/run` marker: the PHP bootstrap and shared scheduler fail closed when the
state is `starting`, `stopping`, or `stopped`, including after reboot. Missing
state means the lifecycle manager has not taken ownership yet.
The cron wrapper checks durable state as well as the ephemeral marker, so a
legacy timer cannot resume a stopped bot after reboot.

`PUT /v1/php/{bot}/scheduler` lets the same owner enable or disable that bot's
entry in the shared scheduler. The agent forwards the change through the
peer-checked root bridge. Enabling requires the bot to be running, its selected
PHP pool and cron entrypoint to pass the root runner's readiness check, and the
shared scheduler service to be active. A root-owned lock serializes roster
changes; the JSON is validated and atomically replaced. The scheduler reloads
the roster and confirms the desired state. Disabling prevents later ticks but
does not kill an in-flight cron; the response reports `pendingDrain` until its
shared PHP lock is released. The owner UI shows desired enablement separately
from recent scheduler health.

This controls t4panel's local PHP entry points, public route, and scheduled
runner. It does not call Telegram `deleteWebhook` or change Telegram's registered
webhook URL. On `pizza-next`, the separate durable receiver can accept local
updates while a bot is stopped; its dispatcher waits for the bot to run.
When intake is explicitly fenced, it rejects delivery for retry. A matching
observed webhook does not prove delivery or exclusive ownership. The manager
fences managed execution rather than revoking the bot's SQL credentials.

The source includes an isolated `t4panel_local_webhook.py` connector for the
local Bot API. It allows numeric loopback endpoints and webhook targets only,
does not retry mutations automatically, and defaults to preserving pending
updates. An untrustworthy response is reported as an unknown outcome. The
connector does not make lifecycle operations change a webhook: credential
provisioning, ownership journaling, handoff, update retention, and
end-to-end recovery remain open. The connector has been used for the test
zone cutovers; it has not been installed or used on original Pizza customers.

The newer source candidate validates a private per-bot configuration file and
offers a read-only observation of whether its URL matches the local Bot API,
is absent, or points elsewhere, along with the reported pending-update count.
It does not expose the URL or prove delivery is healthy. An owner-scoped
observation socket is installed for the test bots on `pizza-next`; treat a
network failure as unknown.
Configuration is read from `/etc/t4panel-webhooks/<botId>.json`: the directory
must be root-owned and private, and each file must be root-owned mode `0600`
with a single link. The JSON fields are `schema` (1), `botId`, `token`,
`target`, `apiHost`, and `apiPort`; `secretToken` and `allowedUpdates` are
optional. Both addresses are numeric loopback addresses, and `target` is an
HTTP URL with an explicit port. Keep these files outside the bot's working
tree and backups intended for tenant download. This configuration is a local
candidate and does not provision, activate, or transfer a webhook.
The source also contains an isolated SQLite update inbox candidate. It commits
an update before returning to its caller, uses `update_id` as a deduplication
key, leases ordered batches and requeues expired unstarted leases. Active leases can be
renewed before expiry for longer-running work. Completed IDs are
retained for at least 30 days to suppress late redelivery; pruning occurs on
completion. A repeated ID with different content is rejected rather than
silently dropped. Older receipts without a content hash are also rejected until
they expire. Once pruned, a repeated ID can be accepted again. A crash after a
bot performs a side effect but before acknowledgement can also repeat work, so
the inbox does not provide exactly-once processing. It is connected to the
test zone's shared receiver and dispatcher; a general outbound retry queue and
customer rollout remain open.
Acknowledgement, rejection and renewal return the number of matching leased
updates; a future executor must treat a smaller count as lost lease ownership.
Executors can persist a started marker before making a request. An expired
started lease remains in the inbox as an uncertain outcome instead of being
automatically replayed. A caller may only release it for retry after proving the
previous execution has stopped and deciding a retry is safe. A local resolution
candidate requires the bot to be stopped, takes its lifecycle and execution
drain locks, and records the explicit retry or acknowledgement decision in the
inbox transaction. An uninstalled root-only command can list up to 100 uncertain
IDs and invoke those decisions. It is not exposed to users or connected to
browser authentication; an owner-facing workflow remains open. Unstarted
expired leases are requeued.
The source also includes an uninstalled bot-scoped agent endpoint and
socket-activated control bridge for listing and resolving uncertain updates.
The bridge checks the agent's Unix peer identity and the agent checks the
matching owner session. Update IDs are transported as decimal strings to avoid
browser number precision loss. Neither the bridge nor the endpoint has been
deployed or verified on a live zone.
The candidate status endpoint reports exact inbox counts and a short-lived
worker observation. Missing, unsafe or older-than-one-minute observations are
reported as unknown; the observation is not proof of webhook ownership or
successful Telegram delivery.

An opt-in agent access-fence candidate can deny a single bot's existing zone
sessions, refresh requests and short-lived read grants by placing a root-owned
marker in a protected directory configured with `T4PANEL_AGENT_ACCESS_GATE_ROOT`.
The root-only helper is limited to the two test bots. Existing requests are not
cancelled, and removing the marker makes still-valid old tokens usable again;
this is not permanent credential revocation or a central placement epoch. It is
not configured or deployed on any live zone.
Each bot's queued payloads are capped at 100,000 updates and 1 GiB; storage
overhead and completed receipts are additional. Rejected new updates must be
retried by the sender.
The receiver authenticates the configured per-bot secret and
returns success only after the inbox commit. It binds to IPv4 loopback, bounds
connection concurrency and request size, and rejects ambiguous framing. The
shared test-zone runtime runs the receiver alongside its dispatcher.
The inbox requires SQLite DELETE journaling with `synchronous=EXTRA`; SQLite
syncs the journal directory at commit in this mode. This relies on the host's
filesystem and storage honoring sync operations; a real power-loss recovery
rehearsal is still required. See the [SQLite synchronous documentation](https://www.sqlite.org/pragma.html#pragma_synchronous).
The inbox now requires an explicit first-time provision and a separate matching
identity seal; normal opens fail closed if either file or required schema is
missing. Interrupted provisioning and existing unsealed inboxes require an
operator recovery procedure and must not be silently initialized.
Each opened inbox also holds a bot-scoped shared file lock; an exclusive holder
can therefore detect open managed inbox handles before an offline replacement.
Direct SQLite access by privileged processes remains outside this protocol.
The `provision-update-inbox.py` helper provisions a fresh inbox
only under `/var/lib/t4panel-updates` for the two approved test bots, requires
root, and refuses existing state. The directory must already be root-owned and
not group- or world-writable. This is not a restore or adoption command.
The guarded dispatcher takes one queued update, records its start and
posts it to that bot's FastCGI socket. It serializes dispatch per bot and
preserves uncertain outcomes rather than replaying them. A lifecycle wrapper
serializes dispatch against start, stop and webhook transition locks. The
shared `pizza-next` service uses this path for the test bots; broader package
compatibility, full handoff and drain testing, retry scheduling, and customer
uncertain-outcome procedures remain open.
The guarded dispatcher also waits for the bot's PHP execution lock to drain
after a successful FastCGI response. This includes shutdown callbacks retained
by the t4panel bootstrap; if the lock does not drain by the deadline, the update
remains uncertain. This can delay a result while other PHP requests are active.
The transport defaults to a loopback client address and an empty query. It can
accept an explicit virtual client address and query parameters for packages that
validate them; those values must come from trusted bot-specific configuration,
never from a webhook request. Package-specific secrets, direct FPM socket
isolation and unpatched Mirzabot compatibility remain to be verified.
The delivery configuration candidate is a private bot-scoped file and must pair
with an authenticated webhook targeting that same bot on the local receiver.
It is not provisioned automatically or exposed through the owner API.
Before a start/attach transition, the coordinator candidate checks that this
configuration matches, the worker observation is fresh and ready, and an
authenticated loopback health request can open the unpaused sealed inbox.
This is a point-in-time readiness check, not a guarantee of later delivery.
The shared runtime checks each
approved bot's configuration and sealed inbox before listening, restricts the
receiver to that roster, and uses bounded dispatch workers. It is installed
and connected to local Telegram for the two test bots on `pizza-next`.
Customer migration still needs verified ownership transfer, restart and
power-loss recovery, host supervision, observability and customer-scale
uncertain-outcome procedures. The test workspace already exposes scoped
inspection and explicit decisions for uncertain updates.
A shared systemd unit and example environment are included. The environment
and bot settings must be root-owned; the unit does not provision inboxes or
register webhooks. Customer enablement requires the remaining migration gates.
An isolated bot-scoped intake fence coordinates with in-flight inbox commits and
returns a retryable failure while paused. The fence does not transfer updates or
establish Telegram ownership; it must remain coupled to a verified transfer and
recovery procedure before being exposed to operators.
An offline snapshot candidate takes the bot lifecycle, PHP/cron drain, dispatch
and intake locks; it requires stopped state and paused intake. It copies SQLite
with the backup API into a private staging directory, checks database integrity
and identity, and records a SHA-256 manifest before publishing the directory.
The snapshot contains private update payloads. An offline restore candidate
checks the manifest, digest, SQLite integrity and identity, and only writes to
an empty stopped, drained, intake-fenced destination. A failed restore can
leave an unsealed database requiring manual recovery. Cross-zone authentication,
rollback and stale-snapshot detection are not yet implemented; a digest alone
does not authenticate a snapshot.
An optional authenticated-restore candidate binds the bot, transfer ID,
snapshot digest, counts and identity seal to an HMAC using a separately supplied
key. An offline destination ledger candidate consumes transfer IDs before
restore and leaves interrupted transfers pending for reconciliation. A local
reconciliation candidate marks a transfer complete only if the stopped,
drained, intake-fenced destination still matches the authenticated snapshot.
Partial or changed restores require manual recovery. This does not encrypt
payloads or establish global freshness: key provisioning, confidential
transport and a central ownership/sequence ledger remain open.
An isolated handoff candidate records a per-bot intent before a webhook
mutation and refuses to repeat an uncertain mutation after interruption. It
pins the relevant configuration with a keyed tag, refuses an unexpected URL,
and confirms the observed URL after a successful response. It is not connected
to live lifecycle control, cannot prove pending-update retention or delivery, and
must not be used for live cutovers without coordinated fencing and recovery.
An isolated coordinator candidate serializes each test bot's lifecycle and
webhook changes: stop drains and fences execution before withdrawal, while
start enables the route but keeps execution fenced and drained through webhook
attachment. A failed withdrawal or uncertain attachment leaves the bot fenced
because the remote mutation may still complete. It is not exposed by the owner API and
does not establish atomicity, delivery retention, or safe cross-zone handoff.
It checks the protected configuration, an unresolved webhook journal, and the
observed local webhook URL before changing lifecycle state. It checks the URL
again before mutation, but the local Bot API offers no compare-and-swap; another
controller could still change it between observation and mutation. The newer
candidate also makes standalone lifecycle
operations reject any unresolved webhook journal while holding the same bot
operation locks. The source also prevents scheduler enable while a webhook
transition is unresolved; disabling remains available. These changes require
isolated verification before activation.
The newer start candidate retains the durable `starting` fence and execution
locks until attachment is confirmed, so an uncertain attachment leaves cron
and PHP fenced. Direct external database and filesystem writers remain outside
this fence. The candidate must not be activated until update delivery and
recovery are verified.
The newer source candidate takes the scheduler-control lock before the
lifecycle operation lock, followed by the webhook journal lock. Standalone
lifecycle changes also take the scheduler-control lock first. These lock
changes require CI and have not been activated on a live zone.
Installing the lifecycle manager candidate also requires the matching
`t4panel_scheduler_control.py`, `t4panel_scheduler_external.py`,
`t4panel_scheduler_cgroup.py`, `t4panel_scheduler_roster.py` and
`t4panel_scheduler_owner.py`, `t4panel_webhook_journal.py` and
`t4panel_webhook_transition.py` modules in its libexec directory; install and
validate the matching runtime bundle as one unit.

`scripts/test-t4panel-lifecycle.py` exercises route failure rollback, stop and
start, busy-lock retry, persistent-state recovery, and peer isolation using a
temporary filesystem. PHP bootstrap and Rust scheduler tests cover the durable
state gate. GitHub Actions also installs the socket and template service on an
ephemeral systemd runner and exercises the real router withdraw/re-enable path
through the peer-checked bridge and Caddy. The full rehearsal passed in
[CI run 46528747825](https://github.com/mehrnet/t4panel/actions/runs/46528747825)
for commit `8e30846db75a6277d39bc14949ffac2e0ef7a726`; it verifies unauthorized
peer denial, start, stop, public-route withdrawal, restart, and serving again
through Caddy. This is not a live cutover or a production-host rehearsal. Keep
the manager disabled until the deployed host sandbox, webhook contract, and
end-to-end rollback are verified.
