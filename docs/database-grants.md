# Tenant database grants

Each bot needs its own panel database account and its own runtime account, both
restricted to its database. MariaDB database-level grant names are patterns:
literal underscores must be escaped. An unescaped underscore or percent can
match another database. Do not reuse an account across bots or assume that a
database name in a configuration file limits that account's actual grants.

The uninstalled `provision-test-database-account.py` candidate prepares a new
`panel` or `runtime` account for one of the two test bots. It derives the
database and local socket from the protected registry, holds the registry lock
and sealed bot mutation fence, requires a root-only credential directory, and
stores a protected recovery record before issuing SQL. A ready receipt binds
the credential file's SHA-256 after the new account authenticates and its own
grants pass a strict check. Existing accounts, runtime files, and registry
bindings are not changed. The credential directory must already exist and be
root-owned with mode 0700. This helper is not installed or authorized for use
on Pizza; the current live agent does not use this dynamic registry.

If preparation fails or is interrupted, the protected record may describe a
partially created account and there is no ready receipt. Do not retry over it,
delete the account, or attach the credential until the actual server state and
all consumers have been inspected. The helper does not perform rebinding,
revoke old grants, fence PHP or cron, or prove that a database mapping is the
only route to the server or that the current socket is the originally intended
server. The protected registry and local database server remain trusted inputs.
The ready receipt describes a point-in-time check: revalidate grants before
using a prepared account. A registry edit alone does not establish that a live
agent has loaded it or provide an automated rollback.
For the existing `8863203143` static pilot, the uninstalled
`prepare-static-pilot-database-account.py` candidate instead pins the running
agent process and single static database binding, tokenizes the PHP config
without executing it, checks the local database matches, and prepares a fresh
runtime or panel account. It does not restart a service, change the config, attach the
credential or revoke any existing account. The supplied executable digest and
the source mapping are operator assertions; a preparation receipt is not a
runtime cutover or proof that other writers have drained.
Its `--check` mode performs those read-only checks without creating a vault or
database account. It does not prove that the configured MariaDB socket is the
intended server or that all external clients are known.
The uninstalled `check-staged-pilot-credential.py` candidate reopens a prepared
credential and its receipt from the protected vault, checks their identity and
integrity against the pinned static binding, and authenticates as that account
to recheck its exact grants. It returns no credentials or grant text. These
checks do not determine whether the account is attached, establish a writer
fence, or authorize an old account's revocation.
Account creation supplies a precomputed native password hash to MariaDB rather
than the plaintext password. Database and audit logs can still contain sensitive
hashes or account metadata; assess and protect those logs before live use.
An isolated test also exercises a synthetic runtime configuration through a
real PHP-FPM pool and the corresponding CLI when changing accounts and rolling
back. That fixture does not establish that a customer's PHP configuration can
be changed automatically or that a live worker has released its old credential.
The uninstalled PHP credential renderer only constructs a replacement in
memory, using validated token offsets and the prepared runtime account. It
does not publish the file or fence any other writer.
Its conservative tokenizer rejects extra credential assignments, direct
compound/reference mutations, includes, globals, variable variables and other
ambiguous constructs. This is not a general PHP static analyzer and does not
prove that a called function or external writer cannot change credentials.
The uninstalled preview command rechecks the prepared account and inputs,
renders and syntax-checks the candidate in memory, and reports only whether a
change would be needed. Its default uses the system PHP CLI; the
`--selected-runtime` mode pins the current test-pilot FPM process, derives
the corresponding root-owned CLI, compares exact version strings and uses that
CLI for tokenization and syntax checks. Neither mode writes the candidate or
executes tenant PHP, and the result does not fence any file writers.
On 2026-12-08 the `d5018d6` selected-runtime preview failed safely on the live
test bot: PHP 8.5's tokenizer was installed inside its version-specific prefix
rather than the system extension directory. The bot config and services were
not changed. The newer candidate resolves and verifies that extension from the
selected installation instead of loading an unrelated system library.
It also verifies that the CLI and tokenizer resolve to the same files from the
running FPM process's mount namespace; the helper fails closed if they differ.
On 2026-12-08 the exact `37ec377` runtime artifact from successful
[CI run 48091979133](https://github.com/mehrnet/t4panel/actions/runs/48091979133)
passed its SHA-256 check and the isolated upgrade/rollback rehearsal
[48096706425](https://github.com/mehrnet/t4panel/actions/runs/48096706425).
Its selected-runtime preview succeeded on `8863203143` with PHP 8.5.13,
reporting that a credential change would be needed and that the rendered
configuration passed syntax checking. The config and observed agent, PHP and
webhook service identities stayed unchanged; no Telegram call occurred. The
temporary files were removed. Both staged accounts remain unattached, and the
old accounts' broader grants remain active. This observation is not a switch,
a writer fence, a recoverable backup, or authorization to revoke credentials.
An isolated editor rehearsal also uses the agent's existing compare-and-swap
file API to reject stale and concurrent UI edits, and checks file ACLs and
the PHP-FPM/CLI result. This does not fence direct filesystem writers or prove
that the currently installed live agent has the same behavior.
An OPcache-enabled rehearsal found that a rapid PHP config replacement may
continue using the previous credentials. Invalidating the affected script in
the same FPM pool is tested separately; the test-only invalidation script is not
an installed endpoint. Before changing a live config, verify the running pool's
actual OPcache settings and do not revoke the previous account prematurely.

The uninstalled agent candidate checks grants on each new panel connection.
It accepts exact database-level grants and exact table-level grants for the
configured schema, plus global `USAGE`. It rejects foreign schemas, wildcard
database patterns, global privileges, grant-option, roles, PUBLIC grants and
unrecognized grant forms. It uses `SHOW GRANTS` without a `FOR` clause because
MariaDB can omit inherited PUBLIC grants from `SHOW GRANTS FOR CURRENT_USER()`.
Each accepted grant must name the authenticated account, so an unfamiliar
representation of a PUBLIC or other recipient fails closed.
The agent returns an unavailable response when the check cannot establish a
restricted account; it never includes credentials or grant text in the response.
Tracked writes that were already accepted may be recorded as indeterminate
when this check fails, and must not be blindly repeated.

This check is defense in depth, not a proof of complete tenant isolation. It
does not limit PHP, cron, other database clients or old agents, and it does not
inspect privileged definer views, routines or triggers. Database grant changes
can race with an already authorized operation. Independently provision and
verify dedicated database accounts, keep administrative credentials private,
and audit shared privileges and definer objects before live migration.

On 2026-12-08, read-only inspection found the existing panel account for test
bot `8863203143` had a grant to another schema, and its separate PHP account
used an unescaped database-level wildcard. Neither credential was changed:
their other consumers have not been ruled out. No candidate grant check has
been deployed to Pizza. Before attaching a new account, verify the live writers,
old credential consumers, target configuration and a usable rollback path.

Later on 2026-12-08, the exact `910421f` runtime artifact from successful
[CI run 48067361903](https://github.com/mehrnet/t4panel/actions/runs/48067361903)
was checksum verified and used to prepare a new scoped runtime account for that
test bot. The credential and readiness receipt are stored in the root-only
vault on Pizza. The account is not attached: the PHP config, existing grants,
and agent, PHP and webhook processes were unchanged, and Telegram was not
contacted. Do not overwrite or delete the protected record as a retry shortcut.

Later the same day, the checksum-verified `61a63ea` runtime artifact from
[CI run 48072493924](https://github.com/mehrnet/t4panel/actions/runs/48072493924)
prepared a separate scoped panel account for the same test bot. The protected
runtime record, bot config, both existing accounts' grants, and agent, PHP and
webhook processes were unchanged; Telegram was not contacted. The staged panel
account is also unattached. These preparations do not eliminate the broad
privileges still held by the old accounts.

The checksum-verified `d48ae93` runtime helper subsequently rechecked both
staged accounts against the live test-bot database and their exact grants. A
temporary `8da4fe9` agent then exercised the prepared panel account as described
in [the sidecar record](pilot-sidecar-check.md). Neither operation attached a
credential or changed the old accounts, bot configuration or services.
