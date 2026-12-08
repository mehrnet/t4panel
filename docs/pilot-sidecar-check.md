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

The uninstalled `check-prepared-panel-sidecar.py` candidate uses a separately
staged panel credential instead of the installed agent's account. It checks
the protected record and actual MariaDB grants before and after the probe and
verifies that the existing agent's static binding and PHP config stay the same.
It does not attach the credential, prove that all other consumers are known,
fence writes, or make the live agent safe to upgrade. Its binary digest and
revision are operator assertions and need independent artifact verification.

## 2026-12-08 prepared-account observation

The exact `8da4fe9b4ad3a9b4773feaeb8308dd6d0a6a98ea` agent and runtime archive
from successful [CI run 48077474653](https://github.com/mehrnet/t4panel/actions/runs/48077474653)
were checksum verified and rehearsed for upgrade and rollback in
[run 48082783177](https://github.com/mehrnet/t4panel/actions/runs/48082783177).
The temporary sidecar used the staged panel account for `8863203143` on Pizza.
It verified authenticated database listing, search and schema metadata, and
denied anonymous and cross-bot access. The old agent and test-bot PHP and
webhook process identities stayed unchanged. The temporary agent and files
were removed, and no Telegram API call occurred. The account remains
unattached to the live agent; the old broader grants are still active.

## 2026-12-08 test-bot observation

The exact `5ce5db418a4613486bccb2a03d7670c09a6f4ade` agent from successful
[CI run 48035932389](https://github.com/mehrnet/t4panel/actions/runs/48035932389)
was staged temporarily on Pizza. Its archive SHA-256 was
`b61e26fa49b558c61fd9ff00a57956067aec8e4df652271696abd7d4ca50eeaf` and its
extracted executable SHA-256 was
`066a63edfc0b47aa326503a999621b19fd1416b03c6bac8f65773357c834a744`.
The `d1f8acf` helper had passed disposable systemd and restricted-MariaDB
[run 48040575524](https://github.com/mehrnet/t4panel/actions/runs/48040575524).
On the live test-bot binding, the sidecar confirmed authenticated and denied
requests, no peer binding, disabled tracked-write features, table search and
one table's schema metadata. The existing agent PID and observed test-bot unit
states did not change; the temporary process and binary were removed. No
Telegram request or mutation was made. The live account's underlying database
grants were not independently audited. This observation does not activate the
candidate or verify the browser, scheduler handoff or bot health.
