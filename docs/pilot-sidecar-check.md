# Read-only Pizza test-bot sidecar

This operator helper is restricted to `8863203143` and an already verified
candidate binary. It starts a temporary, unprivileged loopback agent with a
fresh short-lived key, the test bot's existing database binding and no edit or
file-management configuration. It does not change the existing agent,
services, worktree, database contents, webhooks or schedules. It makes no
Telegram calls and does not print database rows, table names or credentials.

Before use, independently verify the exact successful GitHub Actions run,
archive and extracted binary hashes, and current test-bot placement. The
operator-supplied digest and revision are assertions; the helper does not
authenticate GitHub artifacts. Stage only the binary in a root-owned,
non-writable `/tmp/t4-sidecar-*` directory, with a file name `agent`, and run
`python3 scripts/t4panel_pilot_sidecar.py BINARY SHA256 REVISION` as root. The
helper validates the file, checks its embedded revision as an unprivileged
user, and refuses live access or epoch fences it cannot preserve. Remove the
staged binary and directory afterward.

The probe makes a small number of metadata reads against only the test bot. It
reports HTTP scope, database listing/search, schema metadata, disabled tracked
writes and whether the existing agent PID and test-bot unit states stayed the
same. A successful result is a point-in-time read-only check, not a deployment,
proof of write isolation, proof of bot health, or a scheduler or Telegram
handoff. Never use it to inspect a customer bot or enable this listener for
browser traffic.
