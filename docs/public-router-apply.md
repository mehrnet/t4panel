# Public router apply service

The agent stores validated blocked-path policies in
`/var/lib/t4panel-agent/router-policies`. A systemd path unit starts the
root-owned reconciler when that directory changes. The reconciler includes only
bot IDs with root-owned `<botId>-public-ready` marker files under
`/etc/t4panel-router/ready`; adding a policy cannot make a bot publicly
reachable by itself.
An empty readiness directory renders a deny-all default router with only the
local health endpoint, so removing the final marker withdraws all bot routes.

The reconciler rejects unsafe policy files and paths, renders the generated
multi-bot Nginx configuration, validates it with `nginx -t`, atomically swaps
the active file, reloads the dedicated loopback router, and checks its health
endpoint. A durable journal and previous configuration support recovery after
an interrupted switch. Failed apply or health checks restore and reload the
previous config. The health response includes a digest of the active bot and
policy inventory, so a reload that silently keeps serving the old config fails
verification. Successful applies publish per-bot policy revisions in
`/var/lib/t4panel-router/applied.json`, readable by the agent group; the
authenticated policy API reports a rule as active only when the applied
revision matches the saved one.

## Install prerequisites

The service files are templates in `deploy/`; they are not installed or
enabled on any live zone. GitHub Actions rehearses the agent, router, apply
and path units plus the Caddy-to-Nginx request path on an ephemeral runner.
A separate isolated-zone rehearsal must still verify production Caddy service
permissions, origin TLS, DNS and Cloudflare ingress before considering Pizza.

1. Install Nginx and Python 3. Create the `t4panel-router` user and the
   `t4panel-agent` group. Extract the matching `t4panel-router-<version>.tar.gz`
   CI artifact and install `apply-public-router.py`,
   `public-router-readiness.py`,
   `router-policy-inventory.py`, and `render-public-router.py` as root-owned
   files under `/usr/local/libexec/t4panel/`.
2. Copy `deploy/t4panel-router.example.json` to
   `/etc/t4panel-router/router.json`, set the zone's dedicated domain, and
   make the file root-owned and non-writable by group or other users. Create
   `/etc/t4panel-router/ready` as a root-owned directory.
3. Generate an initial router config using the renderer with an empty
   inventory. It serves only the health endpoint and default 421 while no bot
   has been marked ready. The renderer accepts an inventory JSON path and a
   `--zone-domain` value; set its root, listen, and PID options to match
   `router.json`.
4. Install the router and apply units from `deploy/` and run
   `systemctl daemon-reload`. Start the router; its pre-start commands create
   the request temp directories and run `nginx -t` against the initial config.
   Enable the apply path unit only after the agent is active. After the bot's
   worktree and PHP-FPM socket are ready, run
   `sudo /usr/local/libexec/t4panel/public-router-readiness.py enable BOT_ID`.
   The helper checks the worktree and socket, writes the root-owned marker
   atomically, starts router apply and confirms the bot appears in the applied
   inventory. Before stopping PHP-FPM, run the same command with `disable` and
   require success; withdrawal removes the marker before applying the new
   router inventory. A failed apply restores the previous marker and returns
   an error. This helper is not yet wired into the bot lifecycle API, so a
   caller must not stop the runtime until withdrawal succeeds.
5. Configure the zone's Caddy ingress separately to proxy the intended bot
   hostnames to `127.0.0.1:18443`. Do not replace an existing public listener
   as part of this router rehearsal.

The apply service reads only its root-owned JSON config, the agent's private
policy directory, and root-managed readiness markers. Its status file is
written under systemd's `/var/lib/t4panel-router` state directory with mode
`0640` and group `t4panel-agent`. It does not accept shell commands or Nginx
directives from the browser.

CI run [46369847794](https://github.com/mehrnet/t4panel/actions/runs/46369847794)
passed the complete check workflow, including the packaged-agent policy API,
multi-bot Nginx apply, exact-revision health probe, failure rollback,
interrupted-transaction recovery, systemd service and path activation, and
proxying through the pilot Caddyfile. It verifies readiness rejection without
a PHP socket, successful enable/disable, and marker restoration after an
injected apply-command failure. The Caddy test uses a temporary local TLS
domain and loopback ports. It does not prove production Caddy service
permissions, origin TLS, DNS or Cloudflare ingress on Pizza; an isolated-zone
rehearsal remains required.
