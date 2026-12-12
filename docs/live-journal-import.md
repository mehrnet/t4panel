# Bot-scoped live journal import candidate

The uninstalled test-bot candidate imports retained write outcomes from an
authenticated schema-3 or schema-4 stopped-bot backup into a target journal.
It holds the selected bot's sealed agent mutation lock and a cooperating
control lock, requires that bot's access gate to remain denied, and leaves
other bots' journal operations available. Existing records are never replaced:
identical records are retained, conflicting records or a merge exceeding the
512-record per-bot limit fail. Completed, unconfirmed and indeterminate
outcomes keep their original meaning. The importer does not delete records.

A root-owned `.import-pending-<botId>` marker binds the source backup, target
zone and import operation. A compatible agent refuses that bot's journal reads
and writes while the marker exists, including after an agent restart. Records
are published without replacement and synced before the marker is removed.
Retry the same authenticated backup and operation after interruption. A
failure before the marker is linked can leave a private stage but no imported
records; a failure after publication can leave the import applied without a
success response. Never remove an unfamiliar marker or stage to force progress.
Keep the gate denied and inspect the operation before retrying.

Older agents, including the currently installed `428c1e4` test-zone agent, do
not enforce the per-bot marker. The importer rejects them. Before using this
candidate on a zone, deploy a verified compatible agent and the independent
startup guard after rehearsing the exact deployment and recovery. The
example drop-in runs a root-owned startup guard before the agent; it records
an invocation-specific attestation bound to the executable hash, journal inode
and a root-owned compatibility policy. The importer checks that attestation,
the running agent's authenticated capability, the access gate and the held
mutation fence throughout the import. The policy must contain only exact
binary hashes independently verified to enforce the barrier. A changed policy,
missing guard or unattested service invocation prevents imports. Do not remove
or bypass the guard, change the compatible policy to include an old agent, or
start an older binary while a per-bot marker is unresolved. A privileged
operator who bypasses the service and its guard is outside this protection.

`compatible.json` has schema `{"schema":1,"compatibleSha256":["<sha256>"]}`;
the list must be sorted, unique and contain at most 32 hashes. The policy
directory must already be root-owned mode 0700, and the policy must be
root-owned mode 0600. The guard creates the root-owned mode-0700 attestation
directory after a reboot and rejects an existing unsafe directory or symlink.
The sample service drop-in uses a separate root-controlled guard tools tree
under `/opt/t4panel-agent/journal-import-guard`, so installing it does not
replace Python modules used by other services. Provision that tree from a
checksum-verified artifact and retain it across restarts. The drop-in and
operator command are candidates, not an installed production service. An interrupted
startup can leave a root-owned `.startup-*` temporary file for inspection.

The command authenticates the journal receipt and its binding to the backup
header; it does not verify the entire backup, transfer the database or inbox,
prove that the source snapshot is current, fence PHP or direct database
writers, or establish ownership. It never opens the access gate or activates
a bot. A stale snapshot cannot establish that later operation IDs did not run.
A complete, independently fenced handoff and a compatible rollback protocol
remain necessary before customer migration.

## Rehearsal and staging

The exact `428c1e4` installed agent and `819fc2e` candidate passed an isolated
[upgrade and rollback rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48983227957).
Focused [run 48983148287](https://github.com/mehrnet/t4panel/actions/runs/48983148287)
tested the shipped guard drop-in with service filesystem hardening, cleared
volatile state and unsafe paths. The verified candidate binary is staged under
`/opt/t4panel-agent/releases/819fc2e` on `pizza-next`. Guard tools from
[full CI 48983148290](https://github.com/mehrnet/t4panel/actions/runs/48983148290)
are staged separately under `/opt/t4panel-agent/journal-import-guard`, with
root ownership. A scratch-only probe against the current journal accepted the
candidate and rejected the older agent; no service was restarted. The
installed agent and configuration remain unchanged. The guard and import tool
have not been enabled there.

The separate offline rollback inspection rejects unknown or unfinished journal
stages while holding the journal and both authorized test bots' control and
mutation locks. [Run 48983822555](https://github.com/mehrnet/t4panel/actions/runs/48983822555)
and [exact-binary run 48984031178](https://github.com/mehrnet/t4panel/actions/runs/48984031178)
tested it with real agents. Its observation ceases to be protected when the
context exits; a future deployment driver must maintain the applicable fences
through the switch and recovery. It does not establish a fresh source or
authorize production migration.

A guarded-switch coordinator was exercised with a disposable systemd driver
and an injected installation failure in
[run 48984300469](https://github.com/mehrnet/t4panel/actions/runs/48984300469).
[Run 48984860709](https://github.com/mehrnet/t4panel/actions/runs/48984860709)
also killed that coordinator during installation and recovered the baseline
under the fixture's locks. [Run 48985275455](https://github.com/mehrnet/t4panel/actions/runs/48985275455)
covered seven interruption points, including a verified candidate. That fixture
is not a live deployment driver; a real driver must provide durable, validated
operation records and maintain the required locks through deployment and recovery.
