# Dedicated database account fence candidate

This is an isolated recovery candidate, not an installed service or a public
API. It is restricted to the two authorized test bots and has no command-line
entry point. A trusted root caller supplies the two prepared panel and runtime
accounts and must hold and repeatedly verify the bot's lifecycle, scheduler,
update-intake and agent-write fences. The caller must independently verify
that those accounts are the ones actually used by the bot and agent.

The fence accepts bot-specific generated account names. Existing safe names
are also accepted for the panel account when a protected dynamic registry binds
it to the bot and the running agent uses that registry and the same database
socket. A runtime account with an existing name additionally requires an
unchanged, bot-owned literal `config.php`, inspected with a trusted PHP tokenizer
without executing the tenant code. The running agent must use the same dynamic
worktree parent and see the same worktree and database socket. This recognizes
one configuration format; it does not prove that the bot actually uses that
file or that PHP-FPM sees the same tree or database. A shared tokenizer extension
is checked as a root-owned tool before loading; an explicit trusted module path
can be supplied for a separately installed PHP distribution. It rejects either account
if another registered bot uses that username. Before
changing either account it verifies exact database grants, rejects other host
entries for the same username, and records the operation, socket, MariaDB
process identity and grant hashes in a root-only journal. Passwords are not
stored in the journal. It then locks each account, terminates its existing
sessions and checks that no sessions remain. Account locking alone does not
terminate existing connections; see MariaDB's [account-locking documentation](https://mariadb.com/docs/server/security/user-account-management/account-locking)
and [KILL documentation](https://mariadb.com/docs/server/reference/sql-statements/administrative-sql-statements/kill).

The journal is written and synced before the first account is locked. A retry
for the same operation can finish a partially applied fence; a different
operation, changed grants, an unexpected account host, or a replaced socket or
server is rejected. A completed fence is not silently reinstated if an account
has been unlocked. The code never unlocks an account automatically. A crash or
changed MariaDB process can require operator reconciliation; do not delete the
journal or recreate accounts to bypass it.

Administrative commands are tagged with the bot and operation and their client
is terminated if its coordinator dies. A server-side command already accepted
by MariaDB can outlive that client; the fence refuses to complete or verify
while a matching command is still visible. These checks do not authorize an
automatic release after an interrupted migration.

The coordinated recovery candidate can optionally use this fence and hold a
read lock on the database's current base tables for the capture. It rechecks
the account locks, server identity, local runtime fences, table inventory and
read-lock process before publishing and through the rest of the capture. An
error after a destination is published can leave an uncertain artifact that
must be quarantined and inspected. Locking accounts can roll back their active
transactions, so only a stopped and drained bot may enter this path.

The account fence does **not** prove that these are the only accounts able to
write the schema. Table read locks cover the inventoried tables while held;
they do not permanently prevent later writes or all concurrent DDL, and a
table created and removed between checks may go undetected. Database events,
other accounts, privileged administrators, direct filesystem writers and
Telegram ownership require separate controls. A successful capture still
returns `sourceComplete: false` and `safeToActivate: false`. Do not enable this
candidate on a live zone or treat its output as a complete migration fence.

A read-only inspection on `pizza-next` found that both test bots' panel accounts
have exact database-scoped grants. The first bot's literal `config.php` also
names a distinct, exactly scoped runtime account on the same socket; it was not
executed or changed. The installed agent reports the expected dynamic worktree
configuration. The checksum-verified `e4e007e` offline tools from
[full CI](https://github.com/mehrnet/t4panel/actions/runs/48968608992) later
confirmed that binding, the runtime grants and the agent's actual journal,
worktree and socket views read-only. This does not prove PHP-FPM or every
runtime path uses that configuration. A read-only structural inspection of
the second bot found `getenv(...)` calls in `.botsaz-package-config.php` and
matching literal entries in its `config.php`. The configured runtime account
is distinct from the panel account and authenticated with exactly scoped
grants. No values were printed and the files were not executed. This is a
point-in-time observation, not a supported guarded binding: PHP, CLI or other
code can change the environment or use a different credential.
The guarded runtime candidate passed the isolated
[agent and MariaDB rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48967798979),
including a changed config and an available peer. A separate
[closed-recovery rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48968359814)
captured synthetic Telegram and session state with the fenced database and
prepared an isolated target. Neither rehearsal establishes ownership of a
real Telegram server or authorizes activation. The candidate remains uninstalled.
