# Offline Telegram state installation candidate

This uninstalled helper publishes an authenticated, previously captured local
Bot API state tree for the two designated test bots. It is an offline primitive,
not an operator command, API, scheduler or production cutover procedure. Its
caller must independently fence every source and target Bot API caller, verify
the source closure and ownership, and hold the appropriate migration ownership
and lifecycle locks throughout. The supplied epoch is recorded but is not
verified against a central authority by this helper. It never starts a service,
changes a webhook, contacts Telegram or releases a fence.

The root-only `install()` function in `t4panel_telegram_state_install.py`
authenticates and extracts the bot- and operation-bound archive into a private
staging root. The staging root and journal must be root-owned mode 0700, with
protected ancestors. The target root must be owned by the configured non-root
Bot API service identity and must not be writable by its group or others. The
target and staging directories must be on the same filesystem and cannot
contain each other. The destination directory name is the bot token, as required
by the local Bot API state layout; the token is not written into the journal,
result or helper-generated error messages.

With a bot-scoped lock held, the helper durably records a prepared journal
containing the operation, archive authentication tag and target and tree inode
identities. It then uses pinned directory descriptors and `RENAME_NOREPLACE` to
publish the staged tree, syncs both directories and records completion. It never
overwrites a pre-existing target, including a symlink. A per-bot journal blocks
subsequent installs for that bot until a separate, carefully designed recovery
procedure handles it; another bot uses a separate lock and journal.

Any interruption after a prepared journal, a failed publication, or a failed
sync is an **uncertain outcome**. Do not retry or remove the journal merely
because a target is missing or present. The operator must keep both services
fenced, preserve the archive, staging tree, journal and target, and investigate
against an independent ownership authority. This helper does not implement that
reconciliation, automatic cleanup, rollback, protection against a privileged
external writer, or proof that a running service cannot create or mutate state.
It also cannot prove that older Botsaz workers or local Bot API requests have
drained. Restoring an old journal directory can lose history and is unsafe.

The root-only `inspect()` helper checks the journal against the bot, operation,
epoch, archive tag and a keyed identity commitment, then reports whether the
recorded tree inode is observed in staging or at the target. It does not hash
the tree, prove that data is unchanged, establish durable ownership, or resolve
an interruption; its result always reports that activation is not authorized.

The isolated CI fixture uses synthetic files and disposable service users. It
does not contact Telegram, move customer state or prove real-version behavior.

The separate uninstalled `install_fenced()` wrapper also holds the target's
candidate scheduler-control, lifecycle, intake and dispatch locks. It requires
the target to remain stopped and drained, its public route disabled, intake
paused, and the migration fence to match the supplied bot, epoch and operation.
It refuses an existing target webhook or Telegram-closure journal until a future
reconciliation procedure handles that history, and leaves the fences in place.
These local checks still do not establish
source closure, central ownership, or prevent direct calls to the local Bot API.
The combined fixture journals a synthetic source closure, transfers its
authenticated state over mutually authenticated loopback TLS, and installs it
while the separate target fixture stays fenced. It does not activate either bot.
