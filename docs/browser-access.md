# Direct browser access

Agent candidates reject configured bots that reuse a schema or MariaDB account
on the same socket path, including existing symlink aliases. This catches some
accidental shared bindings; it does not prove that distinct sockets use
different servers or that paths remain unchanged, and it does not verify
grants. Provisioning must still establish actual server identity, bot-specific
credentials and cross-schema denial before a zone can be trusted.

The static frontend sends bot IDs and generated passwords only to
`https://t4panel-api.mehrnet.com/v1/bot-session`. The Worker verifies
the stored digest in D1 and looks up the bot's assigned zone. It sends
a signed 30-second exchange grant to the zone and returns the zone
endpoint, bot ID, and zone-issued access token to the browser.

The browser keeps the token in session storage and sends it to the
assigned zone for workspace operations supported by its installed agent. Access tokens
last up to 60 minutes. The browser tries to refresh directly with
the zone when fewer than five minutes remain. Refresh requires an
unexpired token, and each login can renew for up to eight hours.
Changing a central login password blocks sign-in with the old
password. Previously issued credentials remain usable up to their
zone renewal limit. Removing the bot's access on the old zone is
part of any reassignment.

Password rotation or removal alone does not immediately revoke an existing
zone session. It can continue accessing the zone and refreshing until the
original login's eight-hour renewal deadline; a refresh does not extend that
deadline. On 2026-12-11, the active `pizza-next` agent had neither the
optional access gate nor the epoch fence configured. Do not describe a
password change as an immediate session revocation on this zone.

[CI run 48757534123](https://github.com/mehrnet/t4panel/actions/runs/48757534123)
exercised the central Worker code with a SQLite-backed D1 fixture and a real
disposable agent. It checked rotation, credential removal, retained sessions,
the bounded refresh deadline and cross-bot denial. The fixture is not a live
D1 or deployed-Worker test. A read-only live check confirmed that D1 assigned
both authorized test bots to `pizza-next`; short-lived test grants accessed
only their own files over the zone's HTTPS origin and refreshed successfully.
It did not change passwords, revoke live sessions or exercise a fresh login.

The zone proxy must expose only the routes configured for that zone and its
installed agent. The original fixture exposed file reads, snapshot edits,
database reads and token refresh; current source includes additional scoped
write and management routes, whose deployment must be verified individually.
Use the dedicated HTTPS site in
[`Caddyfile.zone-browser`](../deploy/Caddyfile.zone-browser). Configure
the same zone ID and grant key in the agent and the central Worker's
`ZONE_ROUTES` secret. Its JSON is keyed by zone ID, with an HTTPS
origin `endpoint` and a 64-character hex `key` per entry. Confirm
placement before inserting a bot into the D1 `bot_placements` table.

The browser-facing agent also accepts bot-scoped `GET` and `PUT`
`/v1/router/{bot}/policy` requests. Policies are stored under
`T4PANEL_AGENT_ROUTER_POLICY_ROOT` (the systemd unit creates the configured
0700 state directory and the agent writes 0600 policy files), and updates
require the current ETag in `If-Match`. This
prevents lost edits and cross-bot updates. Saved policies are reconciled by
the root-owned router apply service when it is installed and enabled; the API
reports `applied` only after the router confirms the matching revision. The
service is installed on the separate [new Pizza staging zone](new-pizza-staging.md)
for the two authorized test-bot routes; it is not installed on the original Pizza.

The initial inventory was copied from the Botsaz D1 zones and current bot
deployments. Import includes zone and placement metadata, package versions,
and source timestamps. Deleted deployments are skipped. Inventory entries
do not create credentials or register a browser-facing agent route. The
Botsaz endpoint stored with inventory is for reference. Register the actual
agent origin in `ZONE_ROUTES` after the zone has been configured.

To preserve existing generated passwords, run the compiled
`export-bot-credentials-main.js SOURCE_SQLITE OUTPUT_SQL` on the
verified existing API store. Import the protected SQL into the existing
`t8panel` D1 database after applying its migrations. The t4panel Worker
uses that database to preserve bot credentials and placement. The export contains
digests and leaves any existing destination credential intact.
It does not export one-use codes or legacy session cookies.

## Pizza sign-in pilot

The pilot browser origin for the zone is `https://t4panel-pizza.mehrnet.com`.
The existing `t8panel-pilot-tunnel.service` connects to
`t8panel-pilot-proxy.service` on loopback port 7311. That proxy exposes
session exchange, refresh, and workspace requests from the existing `t8panel-agent.service` on port 7310.
An early pilot served a two-file reviewed snapshot and restricted database
access for bot `8863203143`. Subsequent work introduced a writable live
working-tree mode and additional database operations. Check the installed
agent configuration and actual database grants rather than assuming either
historical mode remains active. Stopping a shared tunnel would affect its
users; rehearse service changes on isolated infrastructure.

In the historical reviewed-snapshot mode, the pilot can edit files already
listed in its reviewed snapshot. The
agent stores changes in its dedicated `T4PANEL_AGENT_EDIT_ROOT`
directory. Give that directory to the agent account with mode `0700`
and add it to the service's writable paths. The original snapshot and
the running bot's files remain separate. Saves compare against the
previous text and reject a stale edit.

The pilot can map several working trees with the root-owned
`T4PANEL_AGENT_WORKTREES` JSON object. Keys are decimal bot IDs and each value
is exactly that bot's direct child directory under
`T4PANEL_AGENT_WORKTREE_PARENT`, for example
`{"8863203143":"/t4panel/8863203143","8973044179":"/t4panel/8973044179"}`.
The parent defaults to `/t4panel`. Each configured path must be exactly the
parent joined with its bot ID. At startup, the agent opens the parent and each
bot directory without following symlinks, rejects duplicate directory
identities, and holds a directory descriptor per bot. The older
`T4PANEL_AGENT_PILOT_WORKTREE` setting still maps to `8863203143`; when both
settings name that bot, their paths must agree. The reviewed-snapshot mode
through `T4PANEL_AGENT_FILE_ROOT` remains available separately.

For dynamic provisioning, set `T4PANEL_AGENT_DYNAMIC_WORKTREES=1` and configure
the parent. The agent retains the parent descriptor and opens a requested bot's
direct child on demand, so a newly created directory is available without
restarting the agent or expanding an environment map. A missing child returns
not found; the agent does not fall back to reviewed-snapshot files in this mode.
On-demand lookup applies the same decimal-ID, no-symlink and no-mount-crossing
checks as the explicit registry.

On a zone, enable this mode only after provisioning filesystem ACLs. The root
helper `scripts/enable-dynamic-worktrees.sh /t4panel` installs
`deploy/t4panel-agent-dynamic-worktrees.conf` as a systemd drop-in for
`t4panel-agent.service`; it refuses an unsafe parent, unexpected ACL entries,
or an unexpected existing drop-in. It sets the parent, enables dynamic lookup,
and adds `/t4panel` to the agent's writable systemd paths. The parent directory should
be root-owned, mode `0711`, with `u:t4panel-agent:rx` so the agent can open it
without getting write access to unprovisioned bot directories. For example:

```sh
install -d -o root -g root -m 0711 /t4panel
setfacl -m u:t4panel-agent:rx /t4panel
```

Before starting the bot runtime (or while that test bot is stopped), run
`sudo bash scripts/provision-worktree-acl.sh BOT_ID RUNTIME_USER`. The helper
backs up the current ACLs, resets ACLs inside that tree, grants the agent and
that bot's runtime user read/write access, grants the dedicated router
identity read-only access, and installs matching default ACLs for new files
and directories. Create the router identity before provisioning with
`useradd --system --no-create-home --shell /usr/sbin/nologin t4panel-router`.
The helper requires a root-owned parent without group or world write access.
It restores the ACL backup if an update fails and refuses hard-linked files.
Other bot runtime users receive no access. The agent's systemd write scope is broad, but the
kernel ACLs remain per tree; the agent service is a trusted zone manager.
This configuration and helper are repository code, not yet activated on Pizza.
CI exercises the helper with separate fixture users, a restrictive umask,
late-created files/directories, router read access, and cross-bot denial. The
fixture in [CI run
46331049194](https://github.com/mehrnet/t4panel/actions/runs/46331049194)
predates the dedicated `t4panel-router` account; the current workflow validates
that identity.
The exact packaged agent also passed these ACL fixtures under the
`t4panel-agent` identity in [CI run
46334030193](https://github.com/mehrnet/t4panel/actions/runs/46334030193),
including a bot directory added after the agent starts. Neither CI result
replaces a systemd-service rehearsal on a host approved for isolation.

The agent validates signed session and read-grant bot IDs as positive decimal
IDs of at most 20 digits; the grant must also match the configured zone and
requested scope. This removes the agent-side two-test-bot token restriction.
The central API and inventory still restrict which bots can receive grants,
and PHP selection and runtime status remain pilot-specific.

Working-tree browsing opens regular files and lists directories directly under
the mapped bot root, independently of the public web router's path policy.
Symlinks, hardlinks and special files cannot be opened. Text files up to 1 MiB
can be saved atomically with stale-edit checks. The agent also supports
create, upload (up to 10 MiB), copy, move and delete operations within the same
bot root. Each operation resolves beneath that bot's retained directory
descriptor; the agent rejects traversal, symlinks, cross-device access and
overwrite targets. The current candidate preserves ownership, mode, POSIX
access ACLs and supported user extended attributes on replacement. Changing
ownership requires the reviewed `CAP_CHOWN` service drop-in; a save fails
closed if the agent cannot preserve the original metadata. See
[runtime isolation](runtime-isolation.md) before enabling the capability.
