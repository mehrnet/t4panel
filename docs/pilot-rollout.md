# Pilot rollout and recorded rehearsals

## Latest read-only Pizza state

On 2026-12-08, a scoped read-only check found the `8863203143` per-bot PHP,
webhook and cron timer units active and enabled. Its working tree was present,
owned by root with mode 0770, at Git revision `6c0944b2cad4`. The older
`t8panel-agent.service` was active with executable SHA-256
`91e8adb4881c5b72c1f1f466293cb27093f5de4be941c2e7dbf94cf89094c3f4`;
`t4panel-agent.service` was inactive. This confirms service and file metadata
only, not delivery, drain, current central placement or recoverability. No
service or bot was changed.

At 16:14 UTC on 2026-12-07, a scoped read-only check found the
`8863203143` PHP and webhook units and cron timer active. Its cron service
and the shared t4panel scheduler were inactive at that moment. The test bot's
working-tree directory was present with mode 0770 and root ownership. This
does not verify its ACLs, database, Telegram delivery, current ownership, or
backup recovery. No service or bot was changed.

On 2026-12-07, a scoped agent and test-bot identity check found the older
`t8panel-agent.service` active as `t8panel-agent`. The newer
`t4panel-agent.service` and Unix identity were absent. `t4pilot886320` had a
unique UID and primary group; this did not prove its full ACL isolation or
verify delivery. No service or bot was changed.

On 2026-12-03, a scoped read-only check of `8863203143` on Pizza found its
t4panel-named PHP, webhook and cron timer units active, with its working tree
and PHP socket present. `t8panel-agent.service` and the shared Botsaz local
Telegram Bot API service were active; `t4panel-agent.service` and the shared
`t4panel-scheduler.service` were inactive. The test bot's local Bot API state
directory was owned by UID/GID 101, mode 0750, and contained one mode-0600
regular file with one link. This is metadata only: it does not prove delivery,
database consistency, recoverability or current central placement. No service
or bot was changed. The directory name contains a credential and is not recorded.

On 2026-12-01 a narrower read-only check on Pizza found
`t8panel-agent.service` active, executing
`/opt/t8panel-agent/current/t8panel-agent` with SHA-256
`91e8adb4881c5b72c1f1f466293cb27093f5de4be941c2e7dbf94cf89094c3f4`.
`t4panel-agent.service` and the shared `t4panel-scheduler.service` were
inactive. The `8863203143` PHP, webhook and cron timer units were active;
its worktree and PHP socket existed. This checks unit state and file/socket
existence only: it does not prove webhook delivery, bot health, current central
placement, or a recoverable backup. No service or bot was changed.
The legacy agent runs as `t8panel-agent` with three service drop-ins; the test
bot's PHP master executable was `/opt/t4panel/php/8.5/usr/sbin/php-fpm8.5`.
Its cron service was inactive between timer runs.

The previous, broader read-only inspection was on 2026-11-30. It made no changes. On
Pizza, `t4panel-8863203143-php.service`,
`t4panel-8863203143-webhook.service`, and
`t4panel-8863203143-cron.timer` were active; the cron service was inactive
between timer runs. `t8panel-agent.service` was active. The newer
`t4panel-agent.service` was inactive, and the dedicated
`t4panel-router` account did not exist. The `t4panel-pizza-pilot-caddy` unit
was enabled but inactive. There was no listener on ports 8443 or 18443;
only the shared Caddy listener on port 443 was open. The `/t4panel` tree and
the test bot tree remained present with the recorded `t4pilot886320`,
`t8panel-agent`, and Caddy ACLs. The candidate router identity and current
ACL helper have not been installed there.

For `8863203143`, the recorded webhook and cron units were the t4panel-named
per-bot pilot units. This does not establish a fully managed multi-bot runtime
or verify the other test bot. The repository's newer agent, router and ACL
changes are not live. Recheck before any rollout; this is a dated observation,
not a current health guarantee. No customer bot was inspected or changed.

The public pilot now uses the [direct browser access flow](browser-access.md).
The loopback owner API and Caddy ingress described below are historical
offline-rehearsal examples. Their credentials commands, database grants and
service procedures do not describe the current Cloudflare D1 login Worker or
the live zone. Do not apply those examples to Pizza. Verify live placement,
identity, session revocation and the exact recovery path before any rollout.

## Historical offline topology

Use a dedicated t4panel ingress host for the web build, owner API, and
placement refresh. On the assigned zone, run the agent on loopback under
its dedicated account. Run [the agent Caddy configuration](../deploy/Caddyfile.agent)
as a separate instance bound to a private interface reachable only from
the owner API host. Use a certificate matching that endpoint and install
its issuing CA in the API trust store. Keep the existing Botsaz listeners
and reverse proxies outside this deployment.

## Historical offline pilot setup

1. Record placement, bot health, public route health, and latest cron
   outcomes for the two approved bot IDs. Confirm the intended zone from
   scoped inventory before every setup or enrollment action.
2. Stage the verified release at `/opt/t4panel/current` with the compiled
   Node API and the web build. Use [the API unit](../deploy/t4panel-api.service)
   under `t4panel-api` and the [refresh service](../deploy/t4panel-placement.service)
   under `t4panel-placement`. Both use the `t4panel-api` group. Install
   root-owned mode 0600 API and placement env files under `/etc/t4panel-api`.
   Give the refresh service alone the D1 Read token. Start one refresh and
   verify the snapshot contains only the expected bots before enabling the
   [timer](../deploy/t4panel-placement.timer).
3. Create separate SELECT-only MariaDB accounts for the two approved schemas.
   Verify each account can list and read its own schema. Verify its grants
   exclude other schemas and write privileges. Keep credentials in the
   agent environment file. Review and hash-pin any source exports before
   the agent can serve them.
4. Start the agent and its private TLS proxy. Configure the latter with
   `T4PANEL_AGENT_PRIVATE_BIND`, `T4PANEL_AGENT_TLS_SITE` (host and port),
   `T4PANEL_AGENT_TLS_CERT`, and `T4PANEL_AGENT_TLS_KEY`. Verify certificates,
   probe the private route, and confirm the proxy rejects writes and the
   capability route. Use the same endpoint in `T4PANEL_AGENT_ROUTES` on the API.
5. Start the owner API and [public ingress](../deploy/Caddyfile.pilot).
   Verify the workspace and that the operator and inventory endpoints
   remain private. Issue one credential at a
   time after verifying ownership and repeat the two-bot file and database
   isolation checks. Recheck the baseline after
   installation and correlate successful reads with the audit records.

## Historical offline fixture credentials

Each session opens one bot workspace. The username is its decimal bot ID.
On the ingress host, run the built credential command under the API
service identity with the same `T4PANEL_ACCESS_DB` as the running API.

```sh
T4PANEL_ACCESS_DB=/var/lib/t4panel-api/access.db node api/dist/bot-password-main.js rotate 8863203143
```

This command affects the offline fixture's local access database; it does not
rotate the current Cloudflare D1 credentials. Do not assume it revokes an
already issued zone token. For the live service, verify the current credential
and token-revocation mechanisms separately before any account operation.

## Historical offline pause or rollback

Revoke the affected bot credentials to stop access. If the failure affects the whole
pilot, stop the t4panel ingress, owner API, refresh timer, private proxy, and
agent. Preserve access state, audit logs, and the previous release for
diagnosis. Recover the agent using the [upgrade runbook](agent-upgrade.md).
The pilot units have no dependency from Botsaz services.

## Historical offline MariaDB schema grants

Confirm the schema name in the approved bot's deployment metadata. Create a
new localhost account for each bot. If the account name already exists,
stop and verify ownership before proceeding. Use a distinct random password
and store it only in the agent's protected configuration.

Escape underscores in a database-level GRANT. MariaDB treats them as
wildcards at that scope. For example, the following is for synthetic
schema `bot_101`. Use the unescaped schema name in the agent connection
configuration. [MariaDB privilege matching](https://mariadb.com/docs/maxscale/maxscale-security/authentication-modules)

```sql
CREATE USER 't4panel_101'@'localhost' IDENTIFIED BY '<generated password>';
GRANT SELECT ON `bot\_101`.* TO 't4panel_101'@'localhost';
SHOW GRANTS FOR 't4panel_101'@'localhost';
```

Before enrollment, verify that the account can read an approved table and
that its grant is confined to the exact schema. Test cross-schema reads and
write denial against disposable fixture data. If setup fails, remove only
the new account created for that attempt. During rollback, stop the agent
before removing the dedicated accounts.

## Historical Pizza cold-cutover rehearsal for bot 8863203143

A disposable copy of the Mirzabot 0.9 working tree ran under a dedicated
PHP 8.2 FPM process on Pizza. The transient service had a private network
namespace and Unix-only sockets. A FastCGI probe reached a separate
MariaDB instance restored from the pilot backup (29 tables), wrote to its
own temporary directory, and could not read the Botsaz peer config or
reach the live TCP database listener.

A one-shot systemd service executed `cronbot/run.php` against the
disposable database with outbound TCP disabled. In the copied tree,
`cronbot/uptime_node.php` needed its old root-level Marzban include
changed to `panels/Api/Marzban.php`. With that job made due in the fixture,
seven jobs ran without recorded errors. The fixture services stopped
after testing. The test did not exercise the recurring timer or real
Telegram and panel requests.

Before cutover, carry the verified include fix into the candidate and
verify the recurring timer, scoped production egress, public routing
rules, and a bot-only Botsaz drain and rollback. Keep the live database
and webhook attached to Botsaz until those checks pass.

The Marzban include fix is now in the staged Pizza working tree. A
disposable systemd timer triggered the dispatcher on a UTC minute
boundary. The run recorded eight jobs with no errors. Botsaz's legacy
scheduler skips a tenant with a drain marker without stopping its shared
service.

Pizza still generates the public host and exact Telegram webhook route
into its shared Botsaz router. The available pin command reloads shared
runtime services and its worker isolation gate applies to the shared FPM
unit. The standalone t4panel Nginx owner is a loopback rehearsal
controller. A live cutover needs a durable per-bot route handoff to its
dedicated runtime that survives Botsaz config regeneration, plus scoped
Telegram egress and a rollback check. The live bot remains with Botsaz.

### Historical dedicated-ingress rehearsals

The following ingress observations describe earlier rehearsals. They are
superseded by the latest read-only state above and must not be used as an
installation recipe without rechecking the host.

The pilot Nginx unit in `deploy/pizza-pilot/` listens on
`127.0.0.1:8443` and accepts only `8863203143.135818.xyz`. It uses a
short-lived self-signed certificate for local validation. Health and
protected-path probes passed over verified TLS. The listener does not
yet have a production FastCGI worker at `/run/t4panel-8863203143/web.sock`
or an external route. Leave port 443 and other Botsaz services with their
existing owners. To stop this listener, disable and stop
`t4panel-pizza-pilot-router.service`.

Before an edge or Telegram handoff, connect the dedicated worker, test
public and webhook requests over this listener, and verify that the
temporary certificate is replaced or explicitly trusted by the ingress
transport.

A disposable instance of the dedicated listener configuration completed
the private TLS-to-FastCGI rehearsal on loopback port 18443. The actual
Mirzabot root and Mini App returned HTTP 200. The probe confirmed that
PHP reached the restored database and could write its own temporary
files. The router returned 404 for configuration, Git metadata, runtime
state, and direct cron access. The UTC timer ran ten jobs with external
network calls disabled. The disposable services stopped after verification.

The persistent listener on 8443 still serves the health check only until
its live worker is wired. Its FastCGI socket and bot-scoped connection to
Pizza's local Telegram Bot API are cutover prerequisites. The live
Botsaz webhook and cron stay attached until those checks pass.

### Historical public t4panel port experiments

An earlier configuration of `t4panel-pizza-pilot-caddy.service` terminated HTTPS on
`8443` for `135818.xyz` and its wildcard. It forwards to t4panel Nginx
over HTTP on `127.0.0.1:18443`. The Nginx backend registers the pilot
bot hostname and returns 421 for unassigned hosts. Future bots need
only a t4panel backend host registration. The Caddy wildcard already
covers them.

The existing Caddy process on `443` has its admin API disabled. The
separate service avoids restarting it and uses the same origin CA.
The pilot still needs its persistent PHP worker before it can handle
bot traffic on the new port.

At the time of that earlier observation, `t4panel-8863203143-php.service` was enabled on Pizza. It
serves the staged tree through its private FastCGI socket and uses the
live bot database over the MariaDB Unix socket. A socket-only probe
verified the expected schema, denied source writes and peer reads, and
wrote and removed a private temporary file. The staged configuration
uses `localhost` to select the database Unix socket.

That router configuration gated public application requests with the
root-controlled `8863203143-public-ready` marker in
`/etc/t4panel-pizza-pilot`. The marker is absent during staging.
Health and denied paths remain testable. The local Bot API connector
and the webhook and timer handoff are still required before activation.

### Historical: direct Caddy FastCGI on port 8443

At the time of this observation, the t4panel Caddy service served static files and forwarded PHP
directly to `/run/t4panel-8863203143/web.sock`. The test bot's public path
rules run before FastCGI and static handling. The PHP service renews
Caddy's socket access on startup. The old t4panel Nginx service is
disabled. The shared Caddy service on port 443 was untouched.

This was a historical live configuration. The current repository candidate
uses Nginx behind Caddy to enforce `disable_symlinks on`; that candidate has
not been deployed. The latest read-only check found neither pilot listener
running. Read the live unit and config before applying either layout.

Rollback files are in `/root/t4panel-caddy-direct.7z2Sjs/previous` on
Pizza. Restore the Caddy and FPM config, both service files and the tree
ACL, then start the old t4panel Nginx service before restarting the
reverted t4panel Caddy service.

Each benchmark issued five warmup requests and 40 timed requests
per path over a reused HTTPS connection to loopback, reading the
full response. The same PHP version, worker and database were used.
This measures light-load latency without Cloudflare or the WAN.

| Request | Before p50 / p95 | Direct p50 / p95 |
| --- | --- | --- |
| Mini App JavaScript | 0.74 / 1.02 ms | 0.58 / 0.69 ms |
| Bot root | 31.22 / 36.60 ms | 30.34 / 38.29 ms |
| Unauthenticated settings API | 6.83 / 8.61 ms | 6.75 / 8.29 ms |
