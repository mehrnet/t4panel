# Workspace deployment on 2026-12-08

The checked `6a1c112` web artifact was deployed as Cloudflare Worker version
`27b92f81-cb5a-432b-bad7-3b13155ed308` with bundling disabled. The release
retained nine hashed assets from the verified `8c50e1f` artifact so already-open
clients can load their previous chunks. The live index, `8863203143`
file-manager route, and all 18 current and retained assets matched their
respective artifacts. The previous Worker version was
`13ebf67d-aacb-4208-9a59-a4699934e25f`. No API Worker or existing zone service
changed.

The exact `6a1c112` agent passed full
[CI run 48126579154](https://github.com/mehrnet/t4panel/actions/runs/48126579154),
all six artifact checksums and isolated upgrade/rollback
[run 48131062144](https://github.com/mehrnet/t4panel/actions/runs/48131062144).
A temporary confined sidecar on Pizza exercised synthetic files with the test
bot runtime identity, including mixed inherited and parent writable paths. It
preserved ownership, ACLs and user attributes, rejected cross-bot access, and
left the test bot config and existing service identities unchanged. It was
removed. The shared agent remains unchanged, and the synthetic check is not an
external-writer fence.

The newer `7f39dc4` agent was verified separately in
[CI run 48135680264](https://github.com/mehrnet/t4panel/actions/runs/48135680264)
and [upgrade/rollback run 48142541560](https://github.com/mehrnet/t4panel/actions/runs/48142541560).
Its six checksums passed, and a temporary confined sidecar on Pizza exercised
read-only preview, recovery of an abandoned synthetic staging instance,
owner-preserving edits and cross-bot denial. The actual test-bot tree and
existing services were unchanged. This agent is not installed on Pizza.

For subsequent workspace-only releases, the `Workspace artifact` GitHub
Actions workflow builds and tests the web package and browser fixtures on an
isolated runner, then publishes a checksummed static archive. It does not
deploy the archive or alter an API Worker or zone service.
