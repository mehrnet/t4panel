# Agent upgrade and rollback

The original-Pizza observations below are historical. The two authorized
test bots now run on `pizza-next`; its installed agent is `428c1e4` from
[CI run 48954952667](https://github.com/mehrnet/t4panel/actions/runs/48954952667).
The exact `198c126` to `428c1e4` artifacts passed an isolated
[upgrade, rollback and session rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48961431145).
Its session cutoff store and executable checksum pin must remain enforced;
rolling back to an agent that ignores the store can revive revoked sessions.
The test-zone write journal is now active too. Preserve its directory and
configuration, and roll back only to a compatible agent that can read the
same journal; an agent started without it can lose operation deduplication.
The shared agent serves both bots, so stopping it interrupts both workspaces.
Recheck the running binary, placement, persistent state and recovery path
before changing it; see [the staging record](new-pizza-staging.md). Customer
Botsaz deployments are outside the current rollout scope.

Rehearse on an isolated host using a dedicated service account, loopback port, and token. Keep the token outside the release directory.

The [systemd unit template](../deploy/t4panel-agent.service) uses a dedicated
`t4panel-agent` system user and group. Put the executable releases under
`/opt/t4panel-agent` and store `T4PANEL_AGENT_LISTEN` and
`T4PANEL_AGENT_TOKEN` in a root-owned, mode 0600 file at
`/etc/t4panel-agent/agent.env`. Use `systemctl stop t4panel-agent` and
`systemctl start t4panel-agent` for the switch. Confirm the unit is active and
check the running process via `systemctl show -p MainPID --value t4panel-agent`.

1. Download the bundle and checksum from the trusted CI run for the intended commit. Run `sha256sum --check` on its checksum file.
2. Extract into a new release directory. Check `t4panel-agent --version` and record the old release path.
3. Stop the agent, atomically replace the `current` symlink with a link to the candidate, and restart `current/t4panel-agent serve` with the same configuration.
4. Verify the version and call `GET /v1/capabilities`. Expect HTTP 200 and contract version 1 with a valid token and HTTP 401 without it.
5. If verification fails, stop the candidate and restore the previous release
   only after confirming it supports every active persistent-state format and
   configuration. Restart it with the same state and repeat the checks.

The agent now persists bot-scoped route policies in the systemd
`/var/lib/t4panel-agent/router-policies` state directory. Preserve that
directory during agent upgrades and include it in the zone recovery plan. The
root-owned router apply state lives separately in `/var/lib/t4panel-router`.
The current policy schema is versioned at the applied-state document; no
destructive migration is performed by an agent upgrade.

GitHub Actions builds the Linux x86-64 release for the musl target and verifies
that it is statically linked and starts in a network-isolated Debian 12
container. Use the artifact and checksum from the exact successful CI run; the
GNU artifact from the initial run was linked against a newer glibc than the
Pizza host and is not the preferred rollout candidate.
Newer artifacts expose `--build-info` as JSON, including the GitHub commit and
target. Compare that identity and the executable checksum with the successful
CI artifact and the running process before declaring an upgrade complete. A
revision is absent or empty when no build revision was supplied; it does not
independently attest the integrity of the executable.

The installed unit completed an upgrade and rollback in a network-isolated
Debian 13 systemd container. Each start verified the running binary, the
dedicated service UID, and HTTP 401 and 200 for unauthenticated and
authenticated requests respectively. The rehearsal used one source revision
built with two version numbers.

## Static candidate rehearsal

The static artifact from [CI run 46316747265](https://github.com/mehrnet/t4panel/actions/runs/46316747265)
for commit `b9959229f88b8a48f953c1a5059fae02148365b0` was verified against its
checksum and rehearsed on a separate Debian 12 server. Its executable SHA-256
was `d6ff8c2d2f65367222ad1a47533ec44da85c08159c6e11eda533c55b58740e27`.
The previously installed Pizza binary copied for the test had SHA-256
`91e8adb4881c5b72c1f1f466293cb27093f5de4be941c2e7dbf94cf89094c3f4`;
the live agent's running executable matched that hash at the time of the
check. Both report version `0.1.0`, so the hash, not the version string,
identifies the candidate.

An isolated, network-disabled MariaDB container held synthetic tables and a
restricted SELECT account. A transient service running as the unprivileged
`nobody` user was started with the installed binary, restarted with the candidate,
and restarted again with the installed binary. The test verified executable
hashes, capability authentication, cross-bot denial, exact pagination,
database-wide table search and composite index/foreign-key metadata. The
temporary service and database were removed afterward. This was a rehearsal
with synthetic settings, not the live Pizza service or a browser test.

That older read-only placement check put `8863203143` on original Pizza; its recorded
PHP, webhook and cron timer units and the zone agent were active. This does not
establish their current health indefinitely. Recheck placement, effective
agent configuration, recovery and impact before a rollout. The candidate has
not been activated on Pizza by this rehearsal.

## Historical exact CI candidate rehearsal

The exact static candidate from [CI run 46320381814](https://github.com/mehrnet/t4panel/actions/runs/46320381814)
for commit `d5aafc18badb8549bfd0328f9746d5b45814a0a7` was rehearsed on the
separate test host `5.8.32.19`, without restarting or changing the live Pizza
agent. The CI tarball checksum passed. Its extracted executable SHA-256 was
`5e7a5d695d161552bab40572fea5c50b3cd66daa435828a64b87ab9ecf5eff5d`, and
`--build-info` reported the expected commit and
`x86_64-unknown-linux-musl` target. The copied installed Pizza executable
used as the rollback baseline matched SHA-256
`91e8adb4881c5b72c1f1f466293cb27093f5de4be941c2e7dbf94cf89094c3f4`.

An isolated MariaDB 11.8 container with networking disabled held 32 synthetic
tables and a SELECT-only account. A transient systemd service ran first with
the installed binary, then the exact candidate, then the installed binary
again for rollback. Each phase checked the running executable hash and
authenticated/unauthenticated capability responses. The candidate passed
cross-bot denial, exact table pagination, database-wide search, and composite
index/foreign-key metadata checks. The rollback restored the installed
executable and passed authentication and database pagination checks. The
service, container, fixture files and temporary directories were removed and
their absence was verified afterward.

This completes the isolated compatibility rehearsal for this CI candidate; it
does not activate the candidate on Pizza. A scoped live rollout remains
separate and requires a fresh ownership and recovery check. At the time of
that rehearsal the agent had no persistent state; current router policy files
must be preserved across subsequent upgrades.

## CI artifact upgrade and rollback rehearsal

[Isolated run 48024052042](https://github.com/mehrnet/t4panel/actions/runs/48024052042)
downloaded and checksum-verified the distinct agent artifacts for `3dd3807`
and `fcc35dc`. In a network-isolated Debian 12 systemd container, a dedicated
service identity ran the baseline, the newer candidate and the baseline again.
Each stage verified the running executable, bot-scoped authorization and a
saved routing policy. An unresolved synthetic write-journal record survived
both switches and remained deduplicated; a separate service retained its PID.
The newer candidate also advertised tracked table imports. No database or live
bot was contacted by this rehearsal. The baseline was an earlier CI artifact,
not the installed Pizza binary; this does not establish a safe Pizza rollout.

The manually dispatchable `agent-upgrade-rehearsal.yml` workflow accepts exact
successful run IDs, commit IDs, archive hashes, tracking-capability flags and
incomplete-import guard flags.
It verifies both provided hashes and embedded build identities before starting
the isolated service. Supply independently verified artifact details and
compare the planned rollout's configuration and persistent state separately;
this fixture does not test Telegram, database traffic or the installed Pizza
service.

On 2026-12-11, [run 48762401726](https://github.com/mehrnet/t4panel/actions/runs/48762401726)
rehearsed the exact `8b7e32c` installed baseline and `8270d6f` candidate.
The candidate was then installed on `pizza-next` with both test bots' lifecycle
and agent mutation locks held. Its bridge and executable were checksum-verified;
the old release and bridge remain under `/opt/t4panel-agent/releases/8b7e32c`
and `/root/t4panel-artifacts/8270d6f/rollback`. Both histories and cross-bot
denial passed after the restart. The other shared services stayed active; this
did not rehearse or switch a customer zone.

## Test-host reassessment

A read-only check on 2026-11-30 found that `5.8.32.19` (`nl.netvps.tr`) is a
Debian 12 host with active Miyan, Caddy, Docker, and other services. Do not use
it for another t4panel rehearsal unless it is explicitly re-isolated and
approved; this check changed nothing on the host. The prior historical
rehearsal record above remains as recorded, but a new dynamic-worktree/systemd
rehearsal needs a host that cannot affect another production service.
