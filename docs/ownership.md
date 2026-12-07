# Migration ownership

Each bot has its own owner session, working tree, database and assigned zone.
The central login Worker verifies bot credentials stored in D1 and issues a
short-lived exchange grant for the assigned zone. The browser then talks to
that zone with a bot-scoped session. Credentials, placement and runtime
ownership are separate facts: a valid login does not prove that the correct
runtime owns Telegram delivery or cron.

The target runtime uses one live Git working tree per bot. File edits take
effect in that tree; Git history, snapshots and upstream updates are separate
operations, not a deployment switch. Those Git management features and the
shared-runtime migration are still in development. See [TODO](../TODO.md) and
[Git history](git-history.md) for what has actually been tested or deployed.

During migration, record the source and target bot identity, placement,
database binding, webhook owner, scheduler owner and recovery point. Fence and
drain one bot before transferring ownership. Never run two webhook consumers
or cron owners for that bot, and do not infer a complete backup from a table
export or a copied Git tree. Once the target accepts writes, rollback must
preserve and reconcile those writes before the source is reactivated.

Only `8863203143` and `8973044179` are authorized for live development.
Customer bots and shared production services must remain undisturbed. Dated
observations and isolated rehearsal evidence are in
[pilot rollout](pilot-rollout.md), [scheduler handoff](botsaz-scheduler-handoff.md)
and [migration safety](migration-safety-candidate.md); recheck the actual
state and recovery path before any live action.
