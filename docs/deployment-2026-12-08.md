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

The `71b7e75` workspace artifact passed
[run 48146660095](https://github.com/mehrnet/t4panel/actions/runs/48146660095)
and was deployed as Worker version `515c0534-dcb0-4882-899a-e7e2d31c4a5f`.
The previous version was `27b92f81-cb5a-432b-bad7-3b13155ed308`. The live
index, test-bot routes and 26 current and retained hashed assets matched the
verified artifacts. The workspace handles the installed pilot agent's older
report, which lacks lifecycle data, as unknown with controls disabled.

The exact `71b7e75` agent passed full
[CI run 48146660097](https://github.com/mehrnet/t4panel/actions/runs/48146660097),
all six checksums and isolated upgrade/rollback
[run 48170168504](https://github.com/mehrnet/t4panel/actions/runs/48170168504).
A temporary confined Pizza sidecar verified read-only previews, recovery,
cross-process locking, ownership and ACL preservation, and peer denial with
synthetic files. The test bot's actual tree, config and existing service
identities were unchanged. The shared agent remains unchanged.

For subsequent workspace-only releases, the `Workspace artifact` GitHub
Actions workflow builds and tests the web package and browser fixtures on an
isolated runner, then publishes a checksummed static archive. It does not
deploy the archive or alter an API Worker or zone service.

On 2026-12-11, the workspace from commit `c8e750e` was deployed as Worker
version `1000c86d-1e16-4b5b-8945-f830d72bf026` after
[workspace CI run 48719164360](https://github.com/mehrnet/t4panel/actions/runs/48719164360)
passed its build, checks and Chromium fixtures, and
[full CI run 48719154991](https://github.com/mehrnet/t4panel/actions/runs/48719154991)
also passed for the same commit. The overview now describes
file saves as changes to the live working tree and links to the existing
single-table row import/export screen. The exact archive checksum was verified;
the previous index matched the recorded deployment before the update. After
deployment, the index, both test-bot SPA routes and all 51 current and retained
assets matched the staged files. No API Worker or zone service changed.

The `eb926b3` workspace was deployed as Worker version
`af75dd89-457e-4a6b-9495-6013630c3b77` after
[workspace CI run 48759463380](https://github.com/mehrnet/t4panel/actions/runs/48759463380)
passed its checks and Chromium fixtures. Git history is visible for any bot;
unsupported agents report it unavailable, including older agents that return
401 for a valid non-pilot session. The index, both test-bot file-manager
routes and all 59 current and retained assets matched the verified deployment.
The generalized zone-agent candidate was not deployed by this web update.

On 2026-12-12, the `f88f945` workspace was deployed as Worker version
`017a62e6-920b-4949-a8d4-55a6ca97c31a` after
[workspace CI run 48932336457](https://github.com/mehrnet/t4panel/actions/runs/48932336457)
passed its build and Chromium checks. Its archive SHA-256 was
`ee1ada16dfbce4f47ea954ad2f3c0a5fb5ca08f68c1ce23e3b319edb0ad3acf7`.
The previous hashed assets were retained; 69 current and retained files and
both test-bot file-manager routes matched the staged files over HTTPS. This
did not exercise a live authenticated browser session or change the API Worker.

Later on 2026-12-12, the `4f911aa` workspace was deployed as Worker version
`97f978f9-d5b7-42d2-8bf4-fcbcf745875e` after
[workspace CI run 48934225815](https://github.com/mehrnet/t4panel/actions/runs/48934225815)
passed its build and Chromium checks; full
[CI run 48934225861](https://github.com/mehrnet/t4panel/actions/runs/48934225861)
subsequently passed. The verified web
archive SHA-256 was
`e735d3d27cacee2c986dda485ea0b73e914da8dee8f6e0e1663ab75841f0011c`.
The owner can load a historical file preview into a clean editor, undo it, and
choose whether to save. The workspace warns before leaving unsaved edits and
keeps them visible on session expiry. The previous assets were retained; 78
current and retained files and both test-bot file-manager routes matched the
staged files over HTTPS. This did not exercise a live authenticated browser
session or change the API Worker or zone services.

The `198c126` workspace was deployed as Worker version
`10a0c530-b902-402a-9865-e9166eacbe8b` after
[workspace CI](https://github.com/mehrnet/t4panel/actions/runs/48945048747),
[agent CI](https://github.com/mehrnet/t4panel/actions/runs/48945013131), and
the isolated [browser ingress rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48947105065)
passed. The web archive SHA-256 was
`74e7fea0371610058b1091a02fd2b5b0c2d03c90d7c566b476d2175fb2576ffd`.
It exposes an owner action to sign out all sessions on zones that support it;
older zones report the action unavailable. All 86 current and retained
files and both test-bot workspace routes matched over HTTPS. No live session
was revoked, and no central API Worker or customer zone was changed.

Later the `6785f13` workspace was deployed as Worker version
`6beabe0e-128f-41b0-b843-5106538dd49b` after
[workspace CI](https://github.com/mehrnet/t4panel/actions/runs/48962438212)
passed its checks and Chromium fixtures. The web archive SHA-256 was
`e40e47ca49e51727eafa21b9fc17998d3a4c29092a8fc8a7ee5204b0e9b6e108`.
It can recover a future epoch-bound session after a verified zone move,
preserves unsaved edits, and does not automatically replay mutations. The
central relocation endpoint remains disabled and has not been deployed as part
of this web update. In-flight reads and writes also handle a concurrent refresh
or move without accepting a later, unrelated sign-in. All 94 current and
retained files and both test-bot workspace routes matched over HTTPS. No
central API Worker or customer zone was changed.

The follow-up `ab3e8e2` workspace was deployed as Worker version
`e759b1d2-6236-4ab7-b38d-4123fb3d84e9` after
[workspace CI](https://github.com/mehrnet/t4panel/actions/runs/48963191591)
passed unit and Chromium checks, including a refresh racing a successful
bot-wide sign-out. Its archive SHA-256 was
`c24216b255d96cb50c6f35f03d793536050bc73fd9163fa1efc4a4a371e68ced`.
It signs out a refreshed descendant of the revoked session without removing
an unrelated new sign-in. All 102 current and retained files and both test-bot
routes matched over HTTPS. The central Worker and customer zones were unchanged.

The `a784516` workspace was deployed as Worker version
`6ee54b45-3ea1-40cd-b10c-c14ad5b78150` after
[workspace CI](https://github.com/mehrnet/t4panel/actions/runs/48972818727)
passed unit and Chromium checks, including a full history, mobile header and
account-switch race. The web archive SHA-256 was
`1e01cf1c7530143b22bb2753b7f882f5a85b74536c1effcac8e330c810ce6cc7`.
It shows each bot's last observed tracked-write history use in the database
and recovery views. All 111 current and retained files and both test-bot
routes matched over HTTPS after propagation. The central API Worker, zone
agent and customer zones were not changed by this static deployment.

The follow-up `a63689e` workspace was deployed as Worker version
`7c355db5-fad1-40b4-ad92-cb18f2cbf9d9` after
[workspace CI](https://github.com/mehrnet/t4panel/actions/runs/48973208453)
passed the same browser checks and the repository's source-size check passed.
Its archive SHA-256 was
`57021ee5de5c5908262af44f5504d62b13683b902237cb0571a44b41a50f4b82`.
The history-capacity state was separated from its presentation without changing
the behavior. All 119 current and retained files and both test-bot routes
matched over HTTPS. No central API Worker or zone service was changed.

Later on 2026-12-12, the `e02cc1a` workspace was deployed as Worker version
`f877e9c1-4dd1-42ba-8f59-82af3cdd766c` from the checksummed archive produced
by [workspace CI run 48995240672](https://github.com/mehrnet/t4panel/actions/runs/48995240672).
Its archive SHA-256 is
`437e1ca2ff291b8da9b4aa122f26b132ab50c530163648034044227d42217d47`.
It can show bounded scheduler output from a supporting agent and remains
compatible with older agents. The deployed agent still predates that feature;
the new panel section is therefore not yet visible on the test zone. The
current and retained assets from prior verified workspace archives were
assembled without a local build; all 144 files and both test-bot file-manager
routes matched over HTTPS. No central API Worker or customer zone was changed.

The follow-up `c9a71ca` workspace was deployed as Worker version
`1bc67118-e0fc-4af4-b2a1-c0a00e94f273` after
[workspace CI run 48998180150](https://github.com/mehrnet/t4panel/actions/runs/48998180150).
Its archive SHA-256 is
`a44e4e6810d1d0407413499b65db0cefbbe80377c2ffcb3955f7670d52ba099c`.
The scheduler output description now matches the persistent-log candidate.
All 152 current and retained files and both test-bot routes matched over
HTTPS. The subsequent `4347ba6` agent rollout exposed both owner-scoped
logs on the test zone. Chromium covered escaped output and the older-agent
fallback in [workspace CI](https://github.com/mehrnet/t4panel/actions/runs/49000587444).
