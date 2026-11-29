# Agent upgrade and rollback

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
5. If verification fails, stop the candidate, point `current` back to the previous release, restart, and repeat the checks.

The current service has no persistent data. Verify data compatibility and recovery separately once the agent manages state.

GitHub Actions builds the Linux x86-64 release for the musl target and verifies
that it is statically linked and starts in a network-isolated Debian 12
container. Use the artifact and checksum from the exact successful CI run; the
GNU artifact from the initial run was linked against a newer glibc than the
Pizza host and is not the preferred rollout candidate.

The installed unit completed an upgrade and rollback in a network-isolated
Debian 13 systemd container. Each start verified the running binary, the
dedicated service UID, and HTTP 401 and 200 for unauthenticated and
authenticated requests respectively. The rehearsal used one source revision
built with two version numbers.
