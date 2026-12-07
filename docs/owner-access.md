# Owner enrollment and access

This is the historical local SQLite, cookie and operator-enrollment fixture;
its routes and credential commands are not the current Cloudflare D1 sign-in
flow. See [direct browser access](browser-access.md) for the deployed model.
Do not assume a password rotation immediately revokes issued zone tokens.

An operator verifies the requester against the existing hosting account or customer record for the specific bot. The operator records the verified identity and bot ID before enrolling the owner. For the pilot, the configured allowlist contains only `8863203143` and `8973044179`. Use synthetic IDs in local tests. A public bot ID is insufficient proof of ownership.

The API access module is called after trusted authentication. It issues an opaque 30-minute cookie with Secure, HttpOnly, SameSite=Strict, and a host-only scope. The picker reads the owner's current grants. Revoking a grant removes access even while the session remains valid. Unauthorized bot requests return 404 before querying inventory. Missing or expired sessions return 401.

Workspace reads resolve the bot's current placement through the inventory interface. Missing, unreachable, future-dated, or at least five-minute-old confirmation returns 503. The confirmation timestamp represents the source observation time. The inventory adapter must use a bounded request deadline and only expose placement metadata.

## API handlers

Use a file-backed SQLite store in a service-owned directory with restricted permissions. The store persists grants and hashes of opaque session tokens and login codes. The process-local store remains available for tests.

- `POST /v1/operator/grant?owner=…&botId=…` requires the operator bearer token. It enrolls the verified owner and returns a one-use login code valid for ten minutes. Deliver the code through the verified owner's contact channel.
- `DELETE /v1/operator/grant?owner=…&botId=…` requires the same operator credential and revokes the grant and its outstanding codes.
- `POST /v1/session` accepts the login code as a bearer token and sets the owner cookie.
- `GET /v1/bots` lists the signed-in owner's grants. Workspace GET routes accept the selected bot as `botId`.

The inventory client sends one bot ID over HTTPS using a dedicated inventory credential. It rejects redirects and response IDs that do not match the request, and sets a two-second deadline. A placement endpoint must return `botId`, `zoneId`, and `confirmedAt` in Unix milliseconds. The existing Botsaz root listing exposes broader inventory, so use a scoped endpoint for the pilot.

## HTTPS entry point

Run `npm run build` at the repository root, then
`npm start --workspace t4panel-api`. The listener binds to `127.0.0.1` on the
port in `T4PANEL_ORIGIN`, which must be an HTTPS URL. Configure:

- `T4PANEL_TLS_CERT` and `T4PANEL_TLS_KEY` for the listener.
- `T4PANEL_ACCESS_DB` for the SQLite file.
- `T4PANEL_OPERATOR_TOKEN` and `T4PANEL_INVENTORY_TOKEN` as distinct random 64-character hex credentials.
- `T4PANEL_PLACEMENT_SNAPSHOT` for a JSON array of observed placement records.
- `T4PANEL_INVENTORY_URL` for the HTTPS placement endpoint, typically the listener's `/v1/inventory/placement`.

The placement route accepts one allowlisted bot ID and returns only its public placement metadata. Publish snapshot updates atomically and retain the source observation timestamp. The live Botsaz feed and pilot ingress still need provisioning.

## Pilot snapshot refresh and ingress

Run `npm run refresh-placement --workspace t4panel-api` after building.
Provide `T4PANEL_D1_ACCOUNT`, `T4PANEL_D1_DATABASE`, a Cloudflare token with
D1 Read in `T4PANEL_D1_READ_TOKEN`, and the destination
`T4PANEL_PLACEMENT_SNAPSHOT`. Supply the D1 token to the refresh job only.
The fixed query selects the two pilot bot IDs and publishes just bot ID,
zone ID, and confirmation time. Confirmation uses the older of the deployment
update and zone heartbeat. Missing or stale placements are omitted.
Request or validation failures leave the previous file in place, and the API
continues to enforce its freshness cutoff. Schedule refreshes within the
five-minute freshness window. [Cloudflare D1 query reference](https://developers.cloudflare.com/api/resources/d1/subresources/database/methods/query/)

Use [the pilot Caddyfile](../deploy/Caddyfile.pilot) on a dedicated t4panel
ingress. Set `T4PANEL_PILOT_SITE`, `T4PANEL_PILOT_BIND`, and
`T4PANEL_UPSTREAM_CA`. Set `T4PANEL_LISTEN_PORT=7443` on the owner API
and point `T4PANEL_WEB_ROOT` at the built `web/dist` directory. Use a backend certificate valid for `127.0.0.1`. The public proxy
serves the workspace and forwards sign-in, picker, and workspace data under the same-origin `/api` prefix. Operator enrollment and
placement inventory stay reachable through the loopback API.
[Verified upstream TLS in Caddy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

With agent routes configured, `GET /t4panel/database?botId=…` lists base
tables. Add `table` to browse rows and use `limit` and `offset` to page.
The API signs a database-scoped grant for the confirmed zone and rechecks
ownership and placement before returning each response. Invalid queries return
400, unavailable tables return 404, and tables without a supported layout
return 422. MariaDB credentials stay on the agent host.

## Audit correlation

The owner API emits JSON records to stdout for enrollment, revocation, session
requests, the bot picker, and workspace reads. Records contain the operation,
HTTP status, generated request ID, and the owner identity when a valid session
exists. Operator actions identify the authenticated operator role. The agent
logs the same request ID, bot, operation, and its own HTTP status. Join the
records by request ID to associate agent activity with the owner identity.
Status can differ if the API rejects a response after rechecking access.

The audit records omit request headers, file and table names, and returned data.
Protect access to the logs because they contain owner and bot identifiers.
