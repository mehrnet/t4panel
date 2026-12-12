# Bot-scoped Git history candidate

The file workspace can show commit summaries for a bot's live Git working tree.
It does not create commits, change files, run hooks, pull updates or activate a
revision. History pages are pinned to the first page's HEAD, so concurrent new
commits do not move earlier entries between pages. History is capped at 100,050
commits and the workspace reports when that cap is reached. A directory without Git and
an unborn HEAD are reported separately. An unavailable or older zone agent
returns an unavailable message. The Pizza pilot was previously observed with
an upstream ref but no HEAD; re-check the live tree before making assumptions.

The newer source candidate accepts any valid bot ID that has an explicit entry
in its root-owned identity mapping. A bot-scoped owner session is still
required, and an unconfigured bot receives an unavailable response. The
workspace shows the control for all bots and reports an unavailable or older
agent when necessary. Some older agents return 401 for unsupported bot IDs;
the workspace does not sign out an otherwise locally valid session for that
response. The generalized agent and bridge are installed on `pizza-next`,
whose mapping remains limited to the two designated test bots. On
2026-12-10, the socket and bridge from the checksum-verified `02816b3`
runtime artifact were enabled on the new `pizza-next` zone for `8863203143`.
History through both a new session and a pre-migration session succeeded;
peer and direct-socket requests were denied. The runtime identity could read
its own Git metadata but not the checked host credentials or isolated peer
rehearsal. This does not establish that Git update, recovery, HTTPS push or
general provisioning are complete.

On 2026-12-11, the exact `8b7e32c` baseline and `8270d6f` candidate artifacts
passed a network-isolated systemd upgrade and rollback in
[run 48762401726](https://github.com/mehrnet/t4panel/actions/runs/48762401726).
The candidate came from successful full
[CI run 48758921807](https://github.com/mehrnet/t4panel/actions/runs/48758921807).
After a read-only sidecar check and a locked preflight, the candidate agent and
bridge were installed on `pizza-next`. Both test-bot histories returned ready
and cross-bot requests were denied through the local agent and public HTTPS.
The previous binary and bridge were retained. This was not a browser-session
test, a third live tenant, a Git push, or a customer rollout.

## Boundary

The browser uses its existing zone session and `GET /v1/git/{botId}/history`.
The agent verifies the zone, session and bot before contacting a Unix socket.
Only the `t4panel-agent` Unix identity can request the root-owned bridge. The
bridge accepts only a bot ID and a bounded cursor; it never accepts a shell
command, repository path or Git arguments from the browser. Root-owned
configuration binds each configured bot to its dedicated runtime identity.
The bridge checks that the identity and primary group are distinct, opens the
bot's real `.git` directory without following directory symlinks, and starts a
fixed read-only Git command as that bot's UID and primary GID without
supplementary groups. Global and system Git configuration, prompts, pagers,
hooks, signatures and replacement objects are disabled. The socket service has
no network and uses CPU, time, memory, process and response limits. The agent
allows at most two concurrent history requests, with excess requests rejected
instead of filling the server's blocking worker pool.

The agent is a trusted mediator, not a sandbox for a compromised agent: it is
authorized to ask the bridge for any configured bot. A dedicated UID and
group alone do not prove filesystem isolation. Before any activation, inspect
the effective filesystem permissions and ACLs for every tenant and sensitive
host path, including the pilot's legacy identity, and prove that a bot UID
cannot read another bot's tree, database credentials or private keys. Retain
the public router's mandatory `.git` and secret-path blocks. An identity or
permissions failure must leave the feature unavailable; never repair it by
running Git as root or opening another tenant's files.

## Configuration and activation

The candidate reads `/etc/t4panel/git-history.json` owned by root with mode
`0600`, beneath root-owned protected directories. It supports at most 2,048
entries and is limited to 256 KiB. For example, an isolated
fixture can map the first test bot to `t4b8863203143` and the second to
`t4b8973044179`:

```json
{"schema":1,"worktreeRoot":"/t4panel","bots":{"8863203143":"t4b8863203143","8973044179":"t4b8973044179"}}
```

The historical `t4pilot886320` identity is also recognized for the first bot,
but it must independently meet the isolation checks. Configuration only
references existing identities; it does not provision users, change ACLs,
create repositories or enable a service. Install the bridge and its Python
dependencies and the socket/service units from the verified runtime artifact
on an isolated zone first. The socket depends on the running t4panel agent and
uses `/run/t4panel-lifecycle/git-history.sock` under the protected lifecycle
tmpfiles directory. Rehearse installation,
authorization, denial, upgrades and removal there before any test-bot rollout.
Do not restart shared production services for the rehearsal.

A read-only Pizza check on 2026-12-07 found `t8panel-agent.service` active as
`t8panel-agent`; the candidate `t4panel-agent.service` and Unix identity were
absent. The pilot UID and primary group were unique at that moment. This is
not proof that its ACLs prevent access to every peer or sensitive host path.
The pilot identity could traverse its own tree and `.git` directory and read
`.git/HEAD`; that limited check did not inspect the rest of the repository.
The host reported Python 3.11, Git 2.39 and systemd 252 on the same date.
Recheck all of these facts before a rollout; this feature's socket explicitly
requires the newer agent service and identity.

The Debian 12 fixture in [CI run 47764608409](https://github.com/mehrnet/t4panel/actions/runs/47764608409)
passed with Python 3.11.2, Git 2.39.5 and systemd 252.39. It exercised the
socket service, bot UID isolation, child cleanup with a shortened fixture
timeout, and backup mount checks in a disposable container. It did not install
or activate anything on Pizza.

The page and bridge are read-only, but `git log` consumes repository metadata
which is controlled by the tenant. Keep Git and Python updated, keep the
systemd sandbox active, enforce the per-bot filesystem boundary and retain the
bounded output and timeout checks. Very large, invalid or unsupported metadata
returns an error rather than partial history.

## Working-tree changes

The deployed agent adds a bounded, owner-scoped Changes view for staged,
unstaged, untracked and conflicted files. It does not update the Git index or
create a commit. Untracked files ignored by Git are omitted. Git can invoke
repository-defined filters while computing status, so the status child requires
`libseccomp.so.2` and is restricted from spawning processes or opening sockets.
If the sandbox is unavailable, or Git emits a warning such as a filter it
cannot run, the operation fails closed instead of reporting a partial result.
On 2026-12-12, the checksum-verified `f88f945` candidate was installed on
`pizza-next` after [full CI](https://github.com/mehrnet/t4panel/actions/runs/48818379911)
and an [exact-artifact upgrade/rollback rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48932328857).
A network-isolated, read-only sidecar observed 13 and 215 change entries for
the two test bots respectively, with their indexes unchanged. Both views and
cross-bot denial passed through the local agent and public HTTPS. The mapping
remains limited to the two test bots. See [file preview](git-file-preview.md)
for the additional read-only commit view. Snapshots, restore, push and package
merges remain separate work.
