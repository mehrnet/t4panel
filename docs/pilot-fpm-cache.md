# Test-pilot PHP config cache candidate

The uninstalled root-only helper is limited to the `8863203143` test bot's
`config.php` and its local FPM socket. It does not update the file or restart
services. It checks the current service identity and bootstrap file, sends a
bounded request through the local FastCGI socket, and removes its randomly
named temporary PHP script from the runtime directory. The script invalidates
only the fixed config path, or reports that this pool has OPcache disabled.
No Telegram API is contacted.

The checks are point-in-time observations. They do not prove that the loaded
FPM configuration matches files on disk, fence bot or agent file edits, drain
existing PHP requests, protect against a tenant that controls the runtime
directory, or prove that other clients stopped using an old database account.
An invalidation is not a credential switch or permission to revoke an account.
Do not install or run the candidate on the live zone until its exact artifact
and a complete recoverable switch have been rehearsed independently.

The separate uninstalled `probe-static-pilot-fpm-database.py` candidate checks
the staged runtime account through the same selected FPM pool. It rechecks the
protected credential, configuration, selected runtime and agent identities,
and checks that FPM sees the same pinned database socket as the host. It
then performs only a connection and `SELECT DATABASE(), CURRENT_USER()`.
Its short-lived PHP script is in a root-controlled directory and contains no
credential; its FPM namespace identity is checked before and after the call.
The bounded request body crosses only the local FastCGI socket. Success does
not attach an account or establish that concurrent workers and other database
consumers have drained.
The check trusts the selected PHP pool and its loaded configuration to handle
the request; file and process checks do not prove which FPM settings are loaded.

The separate uninstalled `snapshot-static-pilot-config.py` candidate writes a
point-in-time preimage of the test pilot's `config.php`, its ownership, mode and
bounded extended attributes into the existing root-only credential vault. The
record can contain bot tokens and other secrets. Its receipt detects accidental
changes, not a malicious root user; partial files must be retained for operator
inspection. The root-only verification command can check a record even when
the pilot is stopped, without printing its contents. The helpers do not change
or restore the config, fence writers, drain requests or establish a complete
bot backup. The separate reconstruction command creates a new root-only
staging directory with the recorded config and metadata; it never replaces the
live file. Its `--verify` mode checks the ready marker and staged content and
metadata again. `--resume` can complete an empty or already-valid stage and is
idempotent for a verified one; it refuses modified or unfamiliar files rather
than overwriting them.
A snapshot alone does not authorize a credential switch.

On 2026-12-08, the exact `f844b6e` runtime from
[CI run 48183341669](https://github.com/mehrnet/t4panel/actions/runs/48183341669),
rehearsed for upgrade/rollback in
[run 48187334231](https://github.com/mehrnet/t4panel/actions/runs/48187334231),
confirmed that the unattached runtime account connects through the pilot's PHP
8.5.13 FPM. The live config, staged records and observed agent, PHP and webhook
service identities did not change; the temporary probe was removed.

The exact `26dc920` runtime from
[CI run 48187237278](https://github.com/mehrnet/t4panel/actions/runs/48187237278),
rehearsed in [run 48190988269](https://github.com/mehrnet/t4panel/actions/runs/48190988269),
saved and verified a root-only config preimage for the same pilot and prepared
a private reconstructed copy. Content, ownership, mode, timestamp and ACL
matched; the live config, staged credentials and observed service identities
remained unchanged. No Telegram API was contacted. The record is point-in-time
and contains secrets; it is not an activated restore or a full bot backup.

The uninstalled `t4panel_pilot_processes.py` candidate reports aggregate
process counts for only the test-pilot Unix identity, grouped by the pilot's
PHP, webhook and cron cgroups. Unclassified processes are counted separately.
It does not stop or signal anything. A stable point-in-time observation is not
a fence, proof that a process cannot start later, or proof that database,
Telegram or other external writers have drained.

On 2026-12-08 the checksum-verified `f8ba5ec` runtime artifact from
[CI run 48082635270](https://github.com/mehrnet/t4panel/actions/runs/48082635270)
was used for a read-only observation of `8863203143` on Pizza. One snapshot
found the test-bot PHP and webhook processes and one cron process in their
expected service cgroups; a later snapshot found the cron inactive, with no
unclassified processes in either snapshot. No service was stopped, and the
temporary files were removed. The observation does not establish a drain or
prevent later processes from starting.
