# Public router apply service

The candidate apply service disables systemd's service start limit because a
legitimate burst of readiness and policy changes can otherwise leave its path
watcher failed. A short pre-apply delay bounds repeated reload work. The
systemd rehearsal exercises more than the default start burst; this is not a
production load test, and the candidate has not been rolled out on the original
Pizza zone. The separate `pizza-next` zone serves the two test-bot routes.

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

The service files in `deploy/` are installed on the separate
[new Pizza staging zone](new-pizza-staging.md), but not on the original Pizza
production zone. The staging zone now serves both authorized test bots.
GitHub Actions rehearses the agent, router, apply,
path, lifecycle socket and Caddy service units on an ephemeral runner. The
Caddy fixture retains the production sandbox, confirms the service cannot
read the tenant worktree, and tests internal TLS plus the Caddy-to-Nginx path
during route withdrawal and restart. The staging record describes subsequent
real DNS, origin TLS and Cloudflare ingress checks for the test hostnames.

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
   an error. The candidate lifecycle manager calls this helper; its bridge is
   installed on the test zone. Do not stop a live runtime until its
   controller has confirmed withdrawal.
5. Configure the zone's Caddy ingress separately to proxy the intended bot
   hostnames to `127.0.0.1:18443`. Do not replace an existing public listener
   as part of this router rehearsal.

The apply service reads only its root-owned JSON config, the agent's private
policy directory, and root-managed readiness markers. Its status file is
written under systemd's `/var/lib/t4panel-router` state directory with mode
`0640` and group `t4panel-agent`. It does not accept shell commands or Nginx
directives from the browser.

CI run [46531318895](https://github.com/mehrnet/t4panel/actions/runs/46531318895)
passed for candidate `d7196878a79169e37778ba4afed251715b02684c`. It includes the
packaged-agent policy API, multi-bot Nginx apply, exact-revision health probe,
failure rollback, interrupted-transaction recovery, systemd service and path
activation, and the peer-checked lifecycle socket. The Caddy service test uses
the repository sandbox, an isolated state directory, and local internal TLS;
its pre-start assertion confirms the service cannot read the tenant tree. It
exercises route withdrawal and restart through Caddy. The agent artifact
digest is
`sha256:84e67287003e2fc7d19a49b6580ca0e317b2f6caad5c71854d88161432d8a5be`.
That CI run did not prove public DNS or Cloudflare ingress. The separate
[staging record](new-pizza-staging.md) describes the later hostname and
origin-TLS checks; production bot routing remains unverified.
