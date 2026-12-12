# Bot-scoped session revocation candidate

The optional zone-side revocation store lets an owner sign out all browser
sessions for one bot. The existing sign-in Worker grants a fixed eight-hour
renewal deadline based on the sign-in second; refresh preserves that deadline.
The zone stores a per-bot cutoff and rejects signed browser sessions whose
original sign-in second is at or before it. It applies the same check to
exchange and refresh requests. A new sign-in in the cutoff second can also be
rejected; wait until the following second. Other bots are unaffected. This does
not change passwords, revoke separate central read grants, abort requests that
were already authorized, or shorten the normal eight-hour deadline by itself.

The feature is off unless `T4PANEL_AGENT_REVOCATION_ROOT` is configured. While
it is off, existing tokens retain their previous behavior and the revoke action
returns unavailable. Before enabling it, provision protected `<bot>.cutoff`
and `<bot>.lock` files for **every** bot served by the agent. A zero cutoff
preserves existing sessions. When configured, missing, malformed, unsafe or
unreadable state fails closed for the affected bot. The test-bot-only helper
`provision-session-revocation.py` creates a new zero state once after recording
a durable, separate root-owned enrollment seal. It refuses to recreate any
missing state while that seal exists, or adopt unsealed existing state. An
interrupted first enrollment requires operator inspection. The seal directory
must be retained separately and is not writable by the agent. This helper is
not a general tenant provisioner.

Each bot's state also records the highest issued-at time observed during a
successful session exchange or refresh. Revocation advances the cutoff to at
least that value, even if the zone clock has subsequently moved backwards.
Updating this watermark and revoking a session share the same bot lock and
durable atomic write. A contended refresh can temporarily fail and be retried.
Before enabling the feature, the operator must establish that the zone clock
is correct and has not moved backwards within the lifetime of existing
sessions. Enrollment initializes the watermark to the current zone time;
earlier clock rollback cannot be reconstructed from existing opaque tokens.
The files used by earlier experimental candidates had a different format and
cannot be substituted for this state.
The watermark records exchanges and refreshes that reached the agent. A
previously unseen signed exchange delayed across a clock rollback is not
represented; a production guarantee needs a coordinated clock and issuance
fence. In-flight requests can also finish after a revoke.

The directory and files are owned by the trusted agent identity and must not be
writable by bot identities. Each update uses a bot-specific lock, rechecks the
caller against the current cutoff, atomically replaces the state file and syncs
the directory. An error after replacement can leave the outcome unknown; the
owner should sign in again and check before assuming any session remains valid.
Other in-flight requests may finish after a revoke.

Persist this state across agent upgrades and restores. Replacing it with an
older state can make previously revoked tokens valid again, even if an
enrollment seal remains. Cross-zone moves must transfer and fence the cutoff
together with ownership before this feature can be considered safe for
migration. An isolated session-aware recovery candidate preserves it through
capture, transfer, target preparation and a fenced monotonic merge. The live
test-zone agent contains the access-fence recheck, but its access gate and the
session-aware transfer are not active; this candidate is not an end-to-end
ownership or session migration protocol. See
[recovery sets](recovery-set.md). A rollback to an agent that does not enforce
this store can also revive revoked
tokens. The optional service drop-in pins the approved executable with a
root-owned `sha256sum --check` file, so an accidental restart with an older
binary fails closed. Keep that pin root-owned and unwritable by the agent;
change it only with a reviewed compatible release. Removing the drop-in,
rolling back the pin, or bypassing systemd also bypasses this protection.
Fence browser access for affected bots before such a rollback and do not
re-enable it until the replacement enforces the retained state. A
password change or credential removal does **not** automatically update the
zone cutoff. A coordinated credential change must fence new logins while the
central credential and zone cutoff change; until that exists, operators must
not claim immediate revocation from password rotation alone.

A live rollout also needs the browser Caddy route for `/v1/session/revoke`,
all enrolled bots' state files, a checked agent and explicit recovery of the
previous service configuration. Its checksum file must contain the approved
agent's SHA-256 followed by two spaces and the exact executable path
`/opt/t4panel-agent/current/t4panel-agent`, then a newline. The file and its
parent must be root-controlled; the service account needs read access. The
example drop-in is not installed merely
because it exists in source. It must not be applied to a shared customer zone
or to a zone whose complete enrollment list has not been verified. Rehearse
upgrade, failure recovery and preservation of existing sessions first.

On 2026-12-12 this opt-in configuration was enabled for the two test bots on
`pizza-next` using agent `198c126`, executable SHA-256
`dc323f2c113f22a7cfdd39e7f2ed9b1d5030d14102527e56321187df8bac3326`.
Its [full CI](https://github.com/mehrnet/t4panel/actions/runs/48945013131),
[exact-binary upgrade rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48947104788)
and [synthetic HTTPS revocation](https://github.com/mehrnet/t4panel/actions/runs/48947105065)
passed. Zero cutoffs preserved the existing sessions, and the public preflight,
unauthenticated denial and preview write denial were checked. No real session
was revoked during rollout. Caddy's previous configuration is retained at
`/root/t4panel-artifacts/session-revocation-198c126/Caddyfile.before`.
Older agents cannot enforce the store and must not be used as automatic
rollback targets. The one-off switch is not crash-journaled.

Later the test zone switched to `428c1e4`, SHA-256
`4c9e7a9c3f277eb20162d1130c7d507e751661f28e4bfcbecf58eca38d8184ea`,
after [full CI](https://github.com/mehrnet/t4panel/actions/runs/48954952667)
and the [exact upgrade and rollback rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48961431145).
The switch retained both existing cutoff states, confirmed preexisting test
sessions and peer denial, and left the scheduler, update receiver and router
processes running. Its root-owned operation journal records switch stages;
it is not an automatic interruption recovery service. The `198c126` baseline
also enforces this state; earlier agents must not be used as rollbacks.

The optional schema-4 stopped test-bot backup records the selected bot's
session cutoff and latest issuance while its session lock and enrollment seal
are checked. The exact installed agent passed the
[backup rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48977360963),
and the two authorized test bots' later encrypted sets were reopened and
verified in isolated containers. This is a point-in-time observation, not a
restoration of session state: subsequent revocations or issuances can make it
stale. Never replace a newer cutoff with the captured value. A live handoff
still requires the independent access gate, ownership and monotonic merge
protocol; see [test-bot backups](test-bot-backups.md).

An uninstalled `20d882f` test-bot recovery candidate can authenticate the
session observation in a schema-4 backup and merge each counter monotonically
into an enrolled target while its access gate and session lock remain held.
The [exact installed-agent rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48978676109)
covered a newer target cutoff, an interrupted merge and retry, changed backup
content, a replaced lock, an agent restart and continued peer access. The
checksum-verified tools archive is staged under
`/root/t4panel-artifacts/session-merge-20d882f`, SHA-256
`55dbe3909a26b70a1f9d8ec9d76faabbf5e4db3be0483bfceb027d1c839f8c44`.
A read-only check authenticated the session observation in each current
`744000b` test-bot set; no target state was merged and no live gate was enabled.

The command authenticates the session receipt and its binding to the backup
header, not the entire backup or the freshness of the source state. It holds a
cooperating control lock and checks a running compatible agent and the denied
gate throughout the merge. A forced interruption can leave the monotonic
update applied even when no success was reported; keep the gate closed, inspect
and retry the same verified set. This does not fence a noncooperating
administrator, establish source ownership, or authorize opening the gate or
activating a bot. An older backup may lack a later source revocation.
