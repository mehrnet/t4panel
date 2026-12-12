# Dedicated database account fence candidate

This is an isolated recovery candidate, not an installed service or a public
API. It is restricted to the two authorized test bots and has no command-line
entry point. A trusted root caller supplies the two prepared panel and runtime
accounts and must hold and repeatedly verify the bot's lifecycle, scheduler,
update-intake and agent-write fences. The caller must independently verify
that those accounts are the ones actually used by the bot and agent.

The fence accepts only distinct, bot-specific generated account names. Before
changing either account it verifies the exact database grants, rejects other
host entries for the same username, and records the operation, socket, MariaDB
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
