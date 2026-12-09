# Local Telegram API bridge

Unmodified bots commonly call `https://api.telegram.org`. A t4panel-only zone
can terminate that name on loopback with Caddy and forward it to the shared
compatibility bridge on `127.0.0.1:48082`; the bridge forwards Bot API methods
to the local Bot API on `127.0.0.1:48081`. This is a zone-wide service, not a
service per bot. It does not configure or migrate Telegram webhook ownership.

In local mode, Telegram's `getFile` response contains an absolute server
path. The bridge replaces it with a signed, bot-bound capability, so existing
code can use `/file/bot<TOKEN>/<file_path>` without reading another bot's
files. Downloads check the signature and open each path component without
following symlinks. The signing key must persist across service restarts and
belong in protected zone backups. Request and error logs must never contain
bot tokens, which are present in API URLs.

## Installation prerequisites

This changes hostname resolution and trusted roots for the entire host. Use it
only on a dedicated t4panel zone, after inspecting existing host and Caddy
configuration. Never overwrite another managed `/etc/hosts` entry or CA.

1. Install the packaged Python modules and service files. The pinned
   `t4panel-telegram-api.service` image uses UID/GID `101:101` for its data;
   verify that identity and storage ownership before using the bridge unit.
   Give that identity traversal on `/var/lib/t4panel-telegram-api` while
   keeping the directory private to other users. The bridge's systemd sandbox
   mounts the local API data read-only and hides bot working trees.
2. Run `provision-telegram-proxy-cert.py` as root. It creates a private CA
   constrained to `api.telegram.org`, a root-only media signing key and a
   Caddy-readable leaf. Install its `ca.crt` into the system CA store and
   update that store. Preserve the CA key and media signing key privately.
3. Configure Caddy's **runtime** logger to filter `request>uri`, then import
   `t4panel-telegram-proxy.Caddyfile`. Disable request access logs for this
   site. Validate and reload Caddy; verify that an upstream failure also does
   not put a synthetic token in its logs. The site accepts only loopback
   clients, regardless of forwarded headers.
4. Start the bridge and only then add marked loopback IPv4 and IPv6 entries
   for `api.telegram.org` to `/etc/hosts`. Verify TLS, PHP cURL, a synthetic
   API request, file downloads, external denial and service recovery. Enable
   the zone-wide certificate timer after verifying Caddy reloads correctly.

For Caddy 2.6, the global logger filter uses an explicit `fields` block:

```caddyfile
log {
    format filter {
        wrap json
        fields {
            request>uri replace REDACTED
        }
    }
}
```

The system CA certificate expires after ten years; the leaf expires after one
year and is renewed when fewer than 30 days remain. The daily timer reloads
Caddy after checking it. Monitor both the timer and certificate expiry. An
interrupted first CA creation is not automatically overwritten; inspect and
recover its protected files instead.

The bridge does not yet solve every compatibility issue: file URI uploads and
application-specific assumptions about local paths still require testing with
real packages. Do not start a second local Bot API owner for an existing bot
merely to test this bridge. Telegram state, pending updates and the existing
owner must be transferred through the tested handoff procedure first.
