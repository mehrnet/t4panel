# Disposable Cloudflare ingress rehearsal

The separate GitHub Actions workflow runs a checksum-verified agent behind the
repository's browser-facing Caddy configuration. It creates synthetic bot
trees and short-lived synthetic grants on the runner, then uses a temporary
Cloudflare Quick Tunnel to exercise HTTPS, browser CORS, token exchange,
bot-scoped access, file edits and stale-write rejection. It does not use a real
bot, database, Telegram token, live zone, production DNS or a customer account.

The workflow pins the Cloudflare client release and verifies its checksum. By
default it uses the previously verified `8da4fe9` agent; a manual run can select
another successful CI run with its commit, archive checksum and binary checksum.
It is separate from offline CI because Quick Tunnels are intended for development
and have no uptime guarantee. A passing result does not verify a custom zone
hostname, DNS records, a production origin certificate, the central login
Worker, the browser itself, or a live migration. See
[Cloudflare's Quick Tunnel documentation](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/).

Focused [run 48086548957](https://github.com/mehrnet/t4panel/actions/runs/48086548957)
passed with the exact `8da4fe9` agent. The tunnel and all fixture processes were
terminated after the check; no live bot or customer account was involved.
