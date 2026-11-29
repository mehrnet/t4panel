# Import a reviewed Git baseline

These notes document prototypes and offline rehearsals. The current
product architecture is the [live working tree](../README.md#target-runtime).


Run `npm run import-baseline --workspace t4panel-api -- BOT_ID STATE_ROOT DEPLOYMENT_JSON REVIEW_JSON REPOSITORY_ROOT`
after building. The command accepts the two approved pilot IDs and requires Git.
Use an existing service-controlled repository root and trusted state snapshot.
The deployment metadata supplies the bot ID, package, version, release path,
and instance path.

The review JSON contains `files`, an array of approved entries with `path`,
`origin`, and `sha256`, and `deleted`, an array of reviewed upstream deletions.
Choose the effective origin for each file and verify that the approved bytes
contain no generated credentials or runtime data. The publisher's source path,
file count, size, UTF-8, and hash checks also apply to baseline imports.

The importer creates a private repository named after the bot. The commit
records release provenance, reviewed file hashes and origins, and explicit
deletions. The commit is pinned at `refs/t4panel/baseline`. Files omitted
from review are excluded without being recorded as deletions. A second
import into an existing baseline repository fails. Repository publication
happens after the commit succeeds.

## Local drafts

The draft uses a separate `refs/t4panel/draft` reference and starts from the
baseline when that reference is absent. Use a Git installation that supports
`git show-ref --exists`. Create, edit, rename, delete, and discard operations
take the caller's expected commit ID and an authenticated actor ID. Updates
compare the old ref atomically, so a stale edit cannot overwrite a newer one.

The draft diff compares the current tree with the pinned baseline. Discard
restores the baseline tree in a new commit, preserving the history and actor
record. Draft updates use a temporary index and leave the baseline checkout
and live deployment untouched. Live activation and deployment
are tracked separately.

Set `T4PANEL_DRAFT_ROOT` on the owner API to opt into draft access. The
service account needs write access to the private repositories. The file
manager's Draft tools can load a draft file, refresh its diff, and apply
changes with the last observed revision. On a conflict the source input
remains in the editor so the owner can review the newer diff before retrying.

The API checks the owner session, bot grant, and current placement. Draft
writes also require the configured site origin and a bounded JSON request.
Draft audit events record the actor, bot, status, and request ID. The draft
tools update Git only. Deployment remains a separate operation.

## Release manifest

After building, run
`npm run release-manifest --workspace t4panel-api -- BOT_ID REPOSITORY_ROOT COMMIT_ID`.
Use the full baseline commit ID or a commit in the draft history. The
manifest includes the bot ID, commit and baseline IDs, package version,
file hashes, byte sizes, origin, and deleted paths.

A file qualifies for shared reuse only if its path and hash match a shared
file in the reviewed baseline. Other files are marked private. The future
release materializer must verify shared artifacts by hash at use time and
route runtime writes to a private path. Manifest generation uses Git objects
and performs no deployment.

## Stage a release

Run `npm run materialize-release --workspace t4panel-api -- BOT_ID COMMIT_ID REPOSITORY_ROOT OUTPUT_ROOT SHARED_ROOT`.
Use service-owned roots. The shared root contains reviewed artifacts named
by their SHA-256 digest. Each shared artifact is verified before its bytes
are copied, and private files are read from the pinned Git commit. Missing
or invalid artifacts abort staging. Deleted paths are omitted.

The command publishes the staged source and manifest under
`OUTPUT_ROOT/BOT_ID/releases/COMMIT_ID` and returns the separate persistent
`OUTPUT_ROOT/BOT_ID/runtime` path. Repeated staging of an existing release
fails. Copies keep an existing release independent of later changes in the
shared store. Runtime user identities, filesystem enforcement, and routing
application writes into the runtime path belong to the deployment integration.

## Rehearse activation

In a disposable staging root, run
`npm run activate-release --workspace t4panel-api -- BOT REVISION EXPECTED REPOSITORIES OUTPUT ENTRYPOINT...`.
For the first selection, pass `initial` as EXPECTED. On subsequent switches,
pass the commit currently recorded in `activation.json`. To rehearse rollback,
select the recorded previous commit and provide its required PHP entrypoints.

The command verifies the staged manifest and file hashes, checks required
entrypoints, and lints PHP with the local PHP CLI. After validation, it updates
one selection record atomically. If validation fails, the record stays at its
previous selection. Use service-controlled directories. An unexpected process
exit can leave an activation lock. Confirm that no activation is running
before clearing it.

This rehearsal updates a selection record. Runtime integration must consume
that record and coordinate permissions, generated configuration, and service
switches before it can serve a release.
