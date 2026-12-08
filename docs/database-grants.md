# Tenant database grants

Each bot needs its own panel database account and its own runtime account, both
restricted to its database. MariaDB database-level grant names are patterns:
literal underscores must be escaped. An unescaped underscore or percent can
match another database. Do not reuse an account across bots or assume that a
database name in a configuration file limits that account's actual grants.

The uninstalled agent candidate checks grants on each new panel connection.
It accepts exact database-level grants and exact table-level grants for the
configured schema, plus global `USAGE`. It rejects foreign schemas, wildcard
database patterns, global privileges, grant-option, roles, PUBLIC grants and
unrecognized grant forms. It uses `SHOW GRANTS` without a `FOR` clause because
MariaDB can omit inherited PUBLIC grants from `SHOW GRANTS FOR CURRENT_USER()`.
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
been deployed to Pizza. The next remediation must test fresh scoped accounts,
an isolated rebinding and rollback before touching the test bot's runtime.
